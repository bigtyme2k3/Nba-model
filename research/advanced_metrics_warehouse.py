"""Read-only descriptive NBA analytics from verified local final-game archives.

No network, prediction imports, model fitting or production writes. A historical
cutoff is a date filter on today's archived outcomes, not a first-observed feed.
"""
from __future__ import annotations
import argparse
import collections
import csv
import hashlib
import json
import math
import re
import sqlite3
import statistics
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path

VERSION = "NBA_METRICS_WAREHOUSE_V1_2026_12_23"
PHASES = {"2": "regular", "3": "postseason", "5": "play_in"}
WINDOWS = {"season": None, "last5": 5, "last10": 10}
COUNT_ALIASES = {
    "pts": ("team_score", "points", "pts"), "fgm": ("field_goals_made", "fg_made"),
    "fga": ("field_goals_attempted", "fg_att"), "three_pm": ("three_point_field_goals_made", "threes_made"),
    "three_pa": ("three_point_field_goals_attempted", "threes_att"),
    "ftm": ("free_throws_made", "ft_made"), "fta": ("free_throws_attempted", "ft_att"),
    "oreb": ("offensive_rebounds", "oreb"), "dreb": ("defensive_rebounds", "dreb"),
    "reb": ("total_rebounds", "rebounds", "reb"), "ast": ("assists", "ast"),
    "stl": ("steals", "stl"), "blk": ("blocks", "blk"), "tov": ("turnovers", "tov"),
    "pf": ("fouls", "pf"),
}
SHOT = ("pts", "fgm", "fga", "three_pm", "three_pa", "ftm", "fta")
TEAM_CONTEXT = ("poss", "game_minutes", "side_minutes", "points_margin", "shared_poss",
                "shot_equiv", "two_pm", "two_pa", "tov_play_denom", "points_three",
                "points_ft", "opp_oreb_chances", "opp_dreb_chances", "oreb_chances", "dreb_chances")
PLAYER_CONTEXT = ("minutes", "plus_minus", "shot_equiv", "two_pm", "two_pa","tov_play_denom",
                  "points_three","points_ft","game_score","team_shot_events_on_est",
                  "teammate_fgm_on_est","oreb_chances_on_est","dreb_chances_on_est",
                  "reb_chances_on_est","team_pts","team_fgm","team_reb","team_ast")

def num(v):
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (ValueError, TypeError):
        return None

def count(v):
    n = num(v)
    return n if n is not None and n >= 0 and n.is_integer() else None

def choose(row, *keys):
    v = [row[k] for k in keys if k in row and row[k] not in (None, "")]
    # Aliased duplicate fields in current team box must agree numerically.
    if not v:
        return None
    if len(v) > 1 and any(num(x) != num(v[0]) for x in v):
        return None
    return v[0]

def counts(row):
    return {k: count(choose(row, *aliases)) for k, aliases in COUNT_ALIASES.items()}

def norm(s):
    return "".join(c for c in unicodedata.normalize("NFKD", str(s or "").lower()) if c.isalnum()).replace("losangelesclippers","laclippers")

def valid_day(d):
    try: return date.fromisoformat(d).isoformat() == d
    except (ValueError, TypeError): return False

def season_start(d):
    day = date.fromisoformat(d)
    return day.year if day.month >= 7 else day.year - 1

def side(row): return str(row.get("home_away") or row.get("team_home_away") or "").lower()
def abbr(row): return str(row.get("team_abbr") or row.get("team_abbreviation") or "").strip()
def team_label(row): return (str(row.get("team_location") or "") + " " + str(row.get("team_name") or "")).strip()
def pid(row): return str(row.get("player_id") or row.get("athlete_id") or "").strip()
def player_label(row): return str(row.get("player_name") or row.get("athlete_display_name") or "").strip()
def boolean(v):
    s = str(v).strip().lower()
    return True if s in {"true", "1", "yes"} else False if s in {"false", "0", "no"} else None

def scoring_valid(r):
    if any(r[k] is None for k in SHOT): return False
    p,fg,fga,tm,ta,ft,fta=(r[k] for k in SHOT)
    return tm <= ta <= fga and 0 <= fg-tm <= fga-ta and ft <= fta and p == 2*fg+tm+ft

def add(*xs):
    return sum(xs) if all(x is not None for x in xs) else None

def times(x, y): return x*y if x is not None and y is not None else None
def sub(x, y): return x-y if x is not None and y is not None else None
def divide(n, d, scale=1.):
    return n/d*scale if n is not None and d is not None and d > 0 else None

def derived(r):
    r.update(shot_equiv=add(r["fga"],times(.44,r["fta"])), two_pm=sub(r["fgm"],r["three_pm"]),
             two_pa=sub(r["fga"],r["three_pa"]),points_three=times(3,r["three_pm"]),points_ft=r["ftm"])
    r["tov_play_denom"]=add(r["shot_equiv"],r["tov"])
    return r

def dot(row, terms):
    vals = [times(row.get(k) if k != "__one" else 1, w) for k, w in terms.items()]
    return add(*vals)

@dataclass(frozen=True)
class Metric:
    name: str
    label: str
    formula: str
    unit: str
    numerator: dict
    denominator: dict
    scale: float = 1.
    estimate: bool = False
    subtract_ratio: tuple | None = None

    def parts(self, row):
        n,d=dot(row,self.numerator),dot(row,self.denominator)
        if n is None or d is None or d < 0: return None
        if self.subtract_ratio is None: return (n,d)
        nn,dd=map(lambda x:dot(row,x),self.subtract_ratio)
        if nn is None or dd is None or dd < 0: return None
        return n,d,nn,dd

    def pool(self, rows):
        parts=[p for r in rows if (p:=self.parts(r)) is not None]
        # Zero-denominator games still contribute observed numerator counts to
        # a pooled ratio (e.g. five assists and zero turnovers). A zero total
        # denominator produces NULL, not infinity or a fabricated zero.
        if not parts: return None,0,None
        totals=[sum(x[i] for x in parts) for i in range(len(parts[0]))]
        value=divide(totals[0],totals[1],self.scale)
        if len(totals)==4:
            value=sub(value,divide(totals[2],totals[3],self.scale))
        # Preserve denominator exposure and number of actually observed rows.
        return value,len(parts),totals[1]

def met(key,label,formula,unit,n,d="__one",scale=1.,estimate=False,second=None):
    n={n:1.} if isinstance(n,str) else n
    d={d:1.} if isinstance(d,str) else d
    return Metric(key,label,formula,unit,n,d,scale,estimate,second)

def pct(key,label,n,d,formula=None,estimate=False):
    return met(key,label,formula or f"100 × {n} / {d}","percent",n,d,100.,estimate)

def shooting(prefix="", label=""):
    p=prefix
    return [
        pct(p+"fg_pct",label+"FG%",p+"fgm",p+"fga"),
        pct(p+"two_pct",label+"2P%",p+"two_pm",p+"two_pa"),
        pct(p+"three_pct",label+"3P%",p+"three_pm",p+"three_pa"),
        pct(p+"ft_pct",label+"FT%",p+"ftm",p+"fta"),
        pct(p+"efg_pct",label+"Effective FG%",{p+"fgm":1.,p+"three_pm":.5},p+"fga",f"100 × ({p}fgm + 0.5 × {p}three_pm) / {p}fga"),
        pct(p+"ts_pct",label+"True shooting%",p+"pts",{p+"shot_equiv":2.},f"100 × {p}pts / (2 × ({p}fga + 0.44 × {p}fta))",True),
        pct(p+"three_pa_rate",label+"3PA share",p+"three_pa",p+"fga"),
        pct(p+"two_pa_rate",label+"2PA share",p+"two_pa",p+"fga"),
        pct(p+"fta_rate",label+"FTA per FGA",p+"fta",p+"fga"),
        pct(p+"ftm_rate",label+"FTM per FGA",p+"ftm",p+"fga"),
        pct(p+"tov_play_pct",label+"Turnover play rate",p+"tov",p+"tov_play_denom",f"100 × {p}tov / ({p}fga + 0.44 × {p}fta + {p}tov)",True),
        pct(p+"three_points_share",label+"Points from 3s",p+"points_three",p+"pts"),
        pct(p+"ft_points_share",label+"Points from FTs",p+"points_ft",p+"pts"),
        met(p+"points_per_shot_equiv",label+"Points per shooting opportunity",f"{p}pts / ({p}fga + 0.44 × {p}fta)","points",p+"pts",p+"shot_equiv",estimate=True),
    ]

TEAM_METRICS = shooting()+shooting("opp_","Opponent ")+[
    met("points_pg","Points per game","PTS / games","points","pts"),
    met("allowed_pg","Points allowed per game","Opponent PTS / games","points","opp_pts"),
    met("margin_pg","Scoring margin","(PTS - opponent PTS) / games","points","points_margin"),
    met("poss_pg","Estimated offensive possessions","(FGA - OREB + TOV + .44 FTA) / games","possessions","poss",estimate=True),
    met("pace48","Estimated pace per 48","48 × shared estimated possessions / game minutes","possessions","shared_poss","game_minutes",48.,True),
    met("off_rating","Estimated offensive rating","100 × PTS / own estimated possessions","points_per_100","pts","poss",100.,True),
    met("def_rating","Estimated defensive rating","100 × opponent PTS / opponent estimated possessions","points_per_100","opp_pts","opp_poss",100.,True),
    met("net_rating","Estimated net rating","Offensive rating - defensive rating","points_per_100","pts","poss",100.,True,({"opp_pts":1.},{"opp_poss":1.})),
    pct("oreb_pct","Offensive rebound rate","oreb","oreb_chances","100 × OREB / (OREB + opponent DREB)"),
    pct("dreb_pct","Defensive rebound rate","dreb","dreb_chances","100 × DREB / (DREB + opponent OREB)"),
    pct("opp_oreb_pct","Opponent offensive rebound rate","opp_oreb","opp_oreb_chances","100 × opponent OREB / (opponent OREB + DREB)"),
    pct("opp_dreb_pct","Opponent defensive rebound rate","opp_dreb","opp_dreb_chances","100 × opponent DREB / (opponent DREB + OREB)"),
    pct("ast_fgm_pct","Assists per made FG","ast","fgm"),
    pct("opp_ast_fgm_pct","Opponent assists per made FG","opp_ast","opp_fgm"),
    met("ast_tov","Assist-to-turnover ratio","AST / TOV","ratio","ast","tov"),
    met("opp_ast_tov","Opponent assist-to-turnover ratio","Opponent AST / opponent TOV","ratio","opp_ast","opp_tov"),
]
for k,label in (("tov","Turnovers"),("ast","Assists"),("oreb","Offensive rebounds"),("dreb","Defensive rebounds"),("stl","Steals"),("blk","Blocks")):
    TEAM_METRICS.extend([
        met(k+"_per100",label+" per 100 estimated possessions",f"100 × {k} / {'opp_poss' if k in ('dreb','stl','blk') else 'poss'}","per_100",k,"opp_poss" if k in ("dreb","stl","blk") else "poss",100.,True),
        met("opp_"+k+"_per100","Opponent "+label.lower()+" per 100 estimated possessions",f"100 × opp_{k} / {'poss' if k in ('dreb','stl','blk') else 'opp_poss'}","per_100","opp_"+k,"poss" if k in ("dreb","stl","blk") else "opp_poss",100.,True),
    ])

PLAYER_METRICS = shooting()+[
    met("minutes_pg","Minutes per game","MIN / played games","minutes","minutes"),
    met("plus_minus_pg","Observed box plus/minus","Box +/- / played games","points","plus_minus"),
    met("game_score_pg","Hollinger Game Score","PTS + .4 FGM - .7 FGA - .4(FTA-FTM) + .7 OREB + .3 DREB + STL + .7 AST + .7 BLK - .4 PF - TOV, per game","score","game_score"),
    met("ast_tov","Assist-to-turnover ratio","AST / TOV","ratio","ast","tov"),
    pct("usage_box_est_pct","Box-estimated usage","tov_play_denom","team_shot_events_on_est","100 × (FGA+.44 FTA+TOV) / estimated team shooting/turnover events during player's minutes",True),
    pct("ast_pct_box_est","Box-estimated assist percentage","ast","teammate_fgm_on_est","100 × AST / (team FGM × MIN / game minutes - own FGM)",True),
    pct("oreb_pct_box_est","Box-estimated offensive rebound percentage","oreb","oreb_chances_on_est","100 × player OREB / estimated rebound chances during player's minutes",True),
    pct("dreb_pct_box_est","Box-estimated defensive rebound percentage","dreb","dreb_chances_on_est","100 × player DREB / estimated rebound chances during player's minutes",True),
    pct("reb_pct_box_est","Box-estimated total rebound percentage","reb","reb_chances_on_est","100 × player REB / estimated combined rebound chances during player's minutes",True),
    pct("team_pts_share","Share of whole-game team points","pts","team_pts"),
    pct("team_ast_share","Share of whole-game team assists","ast","team_ast"),
]
for k,label in (("pts","Points"),("ast","Assists"),("reb","Rebounds"),("oreb","Offensive rebounds"),
                ("dreb","Defensive rebounds"),("three_pm","Threes made"),("three_pa","Threes attempted"),
                ("two_pa","Twos attempted"),("fga","FG attempted"),("fta","FT attempted"),
                ("stl","Steals"),("blk","Blocks"),("tov","Turnovers")):
    PLAYER_METRICS.extend([met(k+"_pg",label+" per game",f"{k} / played games","per_game",k),
                           met(k+"_pm",label+" per minute",f"{k} / MIN","per_minute",k,"minutes"),
                           met(k+"_p36",label+" per 36 minutes",f"36 × {k} / MIN","per_36",k,"minutes",36.)])
CONSISTENCY_STATS=("minutes","pts","ast","reb","three_pm","three_pa","fga","fta","stl","blk","tov")

def read_rows(p):
    with p.open(newline="",encoding="utf-8-sig") as f: return list(csv.DictReader(f))

def grouped(rows,key):
    out=collections.defaultdict(list)
    for r in rows: out[key(r)].append(r)
    return out

def allowed_schedule(schedule,asof,expected_season,ex):
    result={}
    for gid,rs in grouped(schedule,lambda r:str(r.get("game_id") or "")).items():
        if not gid or len(rs)!=1:
            ex["ambiguous_schedule_game"]+=1;continue
        r=rs[0];d=r.get("game_date");phase=PHASES.get(str(r.get("season_type") or ""))
        if not valid_day(d) or season_start(d)!=expected_season:
            ex["invalid_schedule_date_or_season"]+=1;continue
        if d>=asof:
            ex["at_or_after_cutoff"]+=1;continue
        if phase is None:
            ex["unrecognized_or_excluded_phase"]+=1;continue
        if (r.get("status") or r.get("status_type_name"))!="STATUS_FINAL" or ("status_type_completed" in r and boolean(r["status_type_completed"]) is not True):
            ex["not_final"]+=1;continue
        result[gid]=(r,d,phase)
    return result

def valid_team_pair(gid,ts,game,sched,d,season,phase,source,ex):
    if len(ts)!=2 or {side(t) for t in ts}!={"home","away"} or len({abbr(t) for t in ts})!=2 or len({t.get("team_id") for t in ts})!=2:
        ex["invalid_team_pair"]+=1;return None
    output=[]
    for t in ts:
        st=side(t);n=counts(t);teamid=str(t.get("team_id") or "");name=team_label(t);teamabbr=abbr(t)
        if t.get("game_date")!=d or not teamid or not name or not teamabbr or not scoring_valid(n):
            ex["invalid_team_identity_or_scoring"]+=1;return None
        score=count(game.get(st+"_pts"))
        if game.get("game_date")!=d or score!=n["pts"] or score is None or score<=0 or norm(game.get(st+"_team")) not in {norm(name),norm(t.get("team_name"))}:
            ex["game_score_or_identity_conflict"]+=1;return None
        if "home_score" in sched and (count(sched.get(st+"_score"))!=score or str(sched.get(st+"_id"))!=teamid):
            ex["schedule_score_or_identity_conflict"]+=1;return None
        derived(n)
        n["poss"]=add(n["fga"],times(.44,n["fta"]),times(-1,n["oreb"]),n["tov"])
        if n["poss"] is not None and n["poss"]<=0: n["poss"]=None
        output.append(dict(game_id=gid,game_date=d,season=season,phase=phase,source=source,team_id=teamid,team=name,team_abbr=teamabbr,home_away=st,**n))
    for i,r in enumerate(output):
        o=output[1-i]
        if norm(r["team"])==norm(o["team"]):ex["same_team_pair"]+=1;return None
        r.update(opponent_id=o["team_id"],opponent=o["team"],
                 **{"opp_"+k:o[k] for k in (*COUNT_ALIASES,"poss","shot_equiv","two_pm","two_pa","tov_play_denom","points_three","points_ft")})
        r.update(points_margin=r["pts"]-o["pts"],shared_poss=times(.5,add(r["poss"],o["poss"])),
                 oreb_chances=add(r["oreb"],o["dreb"]),dreb_chances=add(r["dreb"],o["oreb"]),
                 opp_oreb_chances=add(o["oreb"],r["dreb"]),opp_dreb_chances=add(o["dreb"],r["oreb"]))
    return output

def roster_rows(game_players,teams,ex):
    ids=collections.Counter(pid(p) for p in game_players); out={r["team_id"]:[] for r in teams};appear=[]
    known={(r["team_abbr"],r["home_away"]):r for r in teams}
    for p in game_players:
        t=known.get((abbr(p),side(p))); i=pid(p);name=player_label(p);m=num(p.get("minutes"));dnp=boolean(p.get("did_not_play"))
        if not t or not i or ids[i]!=1 or not name or p.get("game_date")!=t["game_date"] or norm(team_label(p))!=norm(t["team"]):
            ex["invalid_player_identity"]+=1;continue
        n=counts(p)
        common={k:t[k] for k in ("game_id","game_date","season","phase","source","team_id","team","team_abbr","home_away","opponent_id","opponent")}
        common.update(player_id=i,player=name,position=p.get("position") or p.get("athlete_position_abbreviation") or "",starter=boolean(p.get("starter")))
        status="unknown"
        if dnp is True and m in (None,0) and all(v in (None,0) for v in n.values()):status="did_not_play"
        elif dnp is False and m is not None and 0<m<=88 and scoring_valid(n):status="played"
        elif dnp is False and m==0 and all(v in (None,0) for v in n.values()):status="zero_minutes"
        if status=="played":
            derived(n);n["minutes"]=m;n["plus_minus"]=num(p.get("plus_minus"))
            n["game_score"]=dot(n,{"pts":1.,"fgm":.4,"fga":-.7,"fta":-.4,"ftm":.4,"oreb":.7,"dreb":.3,"stl":1.,"ast":.7,"blk":.7,"pf":-.4,"tov":-1.})
            out[t["team_id"]].append({**common,**n})
        else:ex["player_"+status]+=1
        appear.append({k:common[k] for k in ("game_id","game_date","season","phase","source","team_id","player_id","player")}|{"appearance":status,"reported_minutes":m})
    return out,appear

def set_duration(teams,players,sched,ex):
    period=num(sched.get("status_period")); duration=48+5*(int(period)-4) if period is not None and period.is_integer() and 4<=period<=12 else None
    source="schedule_period" if duration is not None else None
    side_totals={r["team_id"]:sum(p["minutes"] for p in players[r["team_id"]]) for r in teams}
    qualified={}
    for r in teams:
        ps=players[r["team_id"]]
        qualified[r["team_id"]]=len(ps)>=5 and all(sum(p[k] for p in ps)==r[k] for k in SHOT)
    if duration is None and all(qualified.values()):
        # A regulation game uses 240 total player-minutes, each OT adds 25.
        candidate=[48+5*max(0,round((m-240)/25)) for m in side_totals.values()]
        if len(set(candidate))==1 and all(abs(m-5*candidate[0])<=6 for m in side_totals.values()) and candidate[0]<=88:
            duration=candidate[0];source="inferred_player_minutes"
    if duration is None:ex["missing_game_duration"]+=1
    for t in teams:
        group=players[t["team_id"]];m=side_totals[t["team_id"]]
        context=duration is not None and qualified[t["team_id"]] and abs(m-5*duration)<=6
        if not context:ex["player_context_incomplete_team_side"]+=1
        t["game_minutes"]=duration;t["duration_source"]=source;t["side_minutes"]=m;t["player_context_complete"]=int(context)
        for p in group:
            p.update(game_minutes=duration,player_context_complete=int(context),team_pts=t["pts"],team_fgm=t["fgm"],team_ast=t["ast"],team_reb=t["reb"])
            frac=divide(p["minutes"],duration) if context and p["minutes"]<=duration+1 else None
            p["team_shot_events_on_est"]=times(t["tov_play_denom"],frac)
            p["teammate_fgm_on_est"]=sub(times(t["fgm"],frac),p["fgm"])
            # Short samples can produce impossible estimates: do not clamp or publish.
            if p["teammate_fgm_on_est"] is not None and (p["teammate_fgm_on_est"]<0 or (p["ast"] is not None and p["teammate_fgm_on_est"]<p["ast"])):
                p["teammate_fgm_on_est"]=None
            for k,base,actual in (("oreb_chances_on_est",t["oreb_chances"],p["oreb"]),("dreb_chances_on_est",t["dreb_chances"],p["dreb"]),("reb_chances_on_est",add(t["oreb_chances"],t["dreb_chances"]),p["reb"])):
                v=times(base,frac)
                p[k]=v if v is not None and actual is not None and v>=actual else None
            if p["team_shot_events_on_est"] is not None and p["tov_play_denom"] is not None and p["team_shot_events_on_est"]<p["tov_play_denom"]:
                p["team_shot_events_on_est"]=None

TEAM_KEYS=("game_id","game_date","season","phase","source","team_id","team","team_abbr","home_away","opponent_id","opponent")
PLAYER_KEYS=TEAM_KEYS+("player_id","player","position","starter")
TEAM_RAW=tuple(COUNT_ALIASES)+TEAM_CONTEXT+tuple("opp_"+k for k in (*COUNT_ALIASES,"poss","shot_equiv","two_pm","two_pa","tov_play_denom","points_three","points_ft"))+("duration_source","player_context_complete")
PLAYER_RAW=tuple(COUNT_ALIASES)+PLAYER_CONTEXT+("game_minutes","player_context_complete")

def create_game_table(con,name,keys,raw,metrics):
    columns={}
    textkeys=set(keys)-{"season","starter"}|{"duration_source"}
    for key in (*keys,*raw,*(m.name for m in metrics)):
        if key in columns:raise ValueError(f"duplicate column {key}")
        columns[key]="TEXT" if key in textkeys else "INTEGER" if key in ("season","starter","player_context_complete") else "REAL"
    primary="game_id,team_id" if name=="team_game" else "game_id,player_id"
    con.execute(f"CREATE TABLE {name} ({','.join(k+' '+v for k,v in columns.items())}, PRIMARY KEY ({primary}))")
    return tuple(columns)

def write_games(con,name,rows,cols,metrics):
    def record(r):
        rr={**r,**{m.name:m.pool([r])[0] for m in metrics}}
        return [rr.get(k) for k in cols]
    con.executemany(f"INSERT INTO {name} VALUES ({','.join('?' for _ in cols)})",(record(r) for r in rows))

def quantile(values,q):
    x=sorted(values);j=(len(x)-1)*q;i=int(j);return x[i]+(x[min(i+1,len(x)-1)]-x[i])*(j-i)

def distribution(values):
    vals=[x for x in values if x is not None];n=len(vals)
    if not n:return (0,)+(None,)*9
    avg=statistics.mean(vals);sd=statistics.stdev(vals) if n>=2 else None
    q1,q3=quantile(vals,.25),quantile(vals,.75);cv=divide(sd,avg)
    skew=(n/((n-1)*(n-2))*sum(((x-avg)/sd)**3 for x in vals)) if n>=3 and sd and sd>0 else None
    # Retain chronology; do not jump over a missing game to create an artificial lag pair.
    pairs=[(x,y) for x,y in zip(values,values[1:]) if x is not None and y is not None]
    lag=None
    if len(pairs)>=3:
        a,b=zip(*pairs)
        if statistics.pstdev(a)>0 and statistics.pstdev(b)>0:
            am,bm=statistics.mean(a),statistics.mean(b)
            lag=divide(sum((x-am)*(y-bm) for x,y in pairs),math.sqrt(sum((x-am)**2 for x in a)*sum((y-bm)**2 for y in b)))
    return n,avg,sd,cv,statistics.median(vals),q1,q3,q3-q1,skew,lag

def snapshots(con,rows,scope,metrics,asof):
    # Team / player-team profiles, with separate season and phase. Trades not pooled.
    groups=grouped(rows,lambda r:(r["season"],r["phase"],r["team_id"],r.get("player_id","")))
    for (season,phase,team_id,player_id),rs in sorted(groups.items()):
        rs.sort(key=lambda x:(x["game_date"],x["game_id"]))
        # Day-only chronology: duplicates are ambiguous for last-N and lag calculations.
        # Keep the game observations but suppress this profile instead of guessing order.
        if len({r["game_date"] for r in rs})!=len(rs):continue
        last=rs[-1]
        for window,n in WINDOWS.items():
            a=rs[-n:] if n else rs
            key=(asof,scope,season,phase,team_id,player_id,window)
            total_min=sum(r["minutes"] for r in a) if scope=="player" else None
            con.execute("INSERT INTO profile_index VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",(*key,last["team"],last.get("player"),len(a),total_min,a[-1]["game_date"]))
            con.executemany("INSERT INTO profile_metric VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                ((*key,m.name,*m.pool(a)) for m in metrics))
            if scope=="player":
                con.executemany("INSERT INTO player_consistency VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ((*key,k,*distribution([r.get(k) for r in a])) for k in CONSISTENCY_STATS))

def setup(con):
    con.executescript("""
    PRAGMA journal_mode=DELETE;
    PRAGMA synchronous=OFF;
    CREATE TABLE metadata (key TEXT PRIMARY KEY,value TEXT);
    CREATE TABLE source_file (filename TEXT PRIMARY KEY,sha256 TEXT,git_blob_sha1 TEXT,bytes INTEGER);
    CREATE TABLE metric_catalog (scope TEXT,metric TEXT,label TEXT,formula TEXT,unit TEXT,estimated INTEGER,PRIMARY KEY(scope,metric));
    CREATE TABLE exclusions (source TEXT,reason TEXT,n INTEGER,PRIMARY KEY(source,reason));
    CREATE TABLE player_appearance (game_id TEXT,game_date TEXT,season INTEGER,phase TEXT,source TEXT,team_id TEXT,player_id TEXT,player TEXT,appearance TEXT,reported_minutes REAL,PRIMARY KEY(game_id,player_id));
    CREATE TABLE injury_absence (game_id TEXT,player_id TEXT,team_id TEXT,game_date TEXT,report_player TEXT,report_status TEXT,injury_type TEXT,scraped_at TEXT,report_file TEXT,PRIMARY KEY(game_id,player_id));
    CREATE TABLE profile_index (as_of TEXT,scope TEXT,season INTEGER,phase TEXT,team_id TEXT,player_id TEXT,window TEXT,team TEXT,player TEXT,games INTEGER,minutes REAL,latest_game_date TEXT,PRIMARY KEY(as_of,scope,season,phase,team_id,player_id,window));
    CREATE TABLE profile_metric (as_of TEXT,scope TEXT,season INTEGER,phase TEXT,team_id TEXT,player_id TEXT,window TEXT,metric TEXT,value REAL,observed_games INTEGER,denominator_exposure REAL,PRIMARY KEY(as_of,scope,season,phase,team_id,player_id,window,metric));
    CREATE TABLE player_consistency (as_of TEXT,scope TEXT,season INTEGER,phase TEXT,team_id TEXT,player_id TEXT,window TEXT,stat TEXT,observed_games INTEGER,mean REAL,sample_sd REAL,cv REAL,median REAL,p25 REAL,p75 REAL,iqr REAL,adjusted_skew REAL,lag1_corr REAL,PRIMARY KEY(as_of,scope,season,phase,team_id,player_id,window,stat));
    """)
    for scope,metrics in (("team",TEAM_METRICS),("player",PLAYER_METRICS)):
        con.executemany("INSERT INTO metric_catalog VALUES (?,?,?,?,?,?)",((scope,m.name,m.label,m.formula,m.unit,int(m.estimate)) for m in metrics))
    return create_game_table(con,"team_game",TEAM_KEYS,TEAM_RAW,TEAM_METRICS),create_game_table(con,"player_game",PLAYER_KEYS,PLAYER_RAW,PLAYER_METRICS)

def file_info(p):
    b=p.read_bytes()
    return p.name,hashlib.sha256(b).hexdigest(),hashlib.sha1(b"blob "+str(len(b)).encode()+b"\0"+b).hexdigest(),len(b)

def ingest(con,raw,family,year,asof,team_cols,player_cols,seen):
    names={k:raw/f"{family}_{k}_{year}.csv" for k in ("schedule","games","team_box","player_box")}
    if any(not p.is_file() for p in names.values()):raise ValueError(f"Missing source family files: {names}")
    source=f"{family}_{year}";season=year-1 if family=="hoopr" else year
    con.executemany("INSERT INTO source_file VALUES (?,?,?,?)",(file_info(p) for p in names.values()))
    ex=collections.Counter()
    allowed=allowed_schedule(read_rows(names["schedule"]),asof,season,ex)
    gs=grouped(read_rows(names["games"]),lambda r:str(r.get("game_id") or ""))
    ts=grouped(read_rows(names["team_box"]),lambda r:str(r.get("game_id") or ""))
    ps=grouped(read_rows(names["player_box"]),lambda r:str(r.get("game_id") or ""))
    out_t=[];out_p=[];apps=[]
    for gid,(sched,d,phase) in sorted(allowed.items(),key=lambda x:(x[1][1],x[0])):
        if gid in seen:raise ValueError(f"Duplicate game across sources: {gid}")
        seen.add(gid)
        game=gs.get(gid,[])
        if len(game)!=1:ex["missing_or_ambiguous_final_game_summary"]+=1;continue
        teams=valid_team_pair(gid,ts.get(gid,[]),game[0],sched,d,season,phase,source,ex)
        if teams is None:continue
        players,ap=roster_rows(ps.get(gid,[]),teams,ex)
        set_duration(teams,players,sched,ex)
        out_t.extend(teams);out_p.extend(p for group in players.values() for p in group);apps.extend(ap)
    write_games(con,"team_game",out_t,team_cols,TEAM_METRICS)
    write_games(con,"player_game",out_p,player_cols,PLAYER_METRICS)
    con.executemany("INSERT INTO player_appearance VALUES (?,?,?,?,?,?,?,?,?,?)",
                    ((r["game_id"],r["game_date"],r["season"],r["phase"],r["source"],r["team_id"],r["player_id"],r["player"],r["appearance"],r["reported_minutes"]) for r in apps))
    con.executemany("INSERT INTO exclusions VALUES (?,?,?)",((source,k,v) for k,v in sorted(ex.items())))
    snapshots(con,out_t,"team",TEAM_METRICS,asof)
    snapshots(con,out_p,"player",PLAYER_METRICS,asof)
    return {"source":source,"eligible_final_games":len(allowed),"accepted_games":len(out_t)//2,"team_rows":len(out_t),"player_games":len(out_p),"appearance_rows":len(apps),"exclusions":dict(ex)}

INJURY_FILE=re.compile(r"injuries_(\d{4}-\d{2}-\d{2})\.csv")

def injury_reports(raw,asof):
    """Dated daily OUT reports before the cutoff; one row per date and normalized name."""
    rows={};ex=collections.Counter();files=[]
    for p in sorted(raw.glob("injuries_*.csv")):
        m=INJURY_FILE.fullmatch(p.name)
        if not m or not valid_day(m.group(1)) or m.group(1)>=asof:continue
        files.append(p)
        for r in read_rows(p):
            d=r.get("game_date");name=str(r.get("player") or "").strip()
            if d!=m.group(1):ex["injury_date_mismatch"]+=1;continue
            out=boolean(r.get("is_out")) is True and str(r.get("severity") or "").upper()=="OUT" and str(r.get("status") or "").lower()=="out"
            if not out:ex["injury_not_out"]+=1;continue
            scraped=str(r.get("scraped_at") or "")[:10]
            # The report must be that slate's report, not a stale or future copy.
            if not valid_day(scraped) or abs((date.fromisoformat(scraped)-date.fromisoformat(d)).days)>1:ex["injury_report_time_mismatch"]+=1;continue
            if not norm(name):ex["injury_missing_name"]+=1;continue
            rows.setdefault((d,norm(name)),{**r,"report_file":p.name})
    return list(rows.values()),files,ex

def reconcile_injuries(con,reports,ex):
    """Fill box-score gaps with injury-report absences: name -> unique season player -> team -> that day's game.

    Never overrides a box-score record. The team is inferred from the player's
    own appearances before and after the date and must agree (trade windows skip).
    """
    con.row_factory=None
    seasons=collections.defaultdict(lambda:collections.defaultdict(set))
    history=collections.defaultdict(list)
    for gid,d,season,team,player_id,name in con.execute("SELECT game_id,game_date,season,team_id,player_id,player FROM player_appearance"):
        seasons[season][norm(name)].add(player_id);history[(season,player_id)].append((d,team,name))
    for h in history.values():h.sort()
    games=grouped(con.execute("SELECT season,team_id,game_date,game_id,phase,source,team,team_abbr FROM team_game").fetchall(),lambda r:(r[0],r[1],r[2]))
    recorded={(g,p):a for g,p,a in con.execute("SELECT game_id,player_id,appearance FROM player_appearance")}
    added=[]
    for r in sorted(reports,key=lambda r:(r["game_date"],norm(r["player"]))):
        d=r["game_date"];season=season_start(d);ids=seasons.get(season,{}).get(norm(r["player"]),set())
        if len(ids)!=1:ex["injury_name_unmatched" if not ids else "injury_name_ambiguous"]+=1;continue
        player_id=next(iter(ids));h=history[(season,player_id)]
        before=[x for x in h if x[0]<d];after=[x for x in h if x[0]>d]
        teams={x[1] for x in (before[-1:]+after[:1])}
        if len(teams)!=1:ex["injury_team_ambiguous"]+=1;continue
        team=teams.pop()
        if r.get("team") and not any(norm(r["team"]) in (norm(x[6]),norm(x[7])) for x in games.get((season,team,d),[])):ex["injury_team_conflict"]+=1;continue
        g=games.get((season,team,d),[])
        if len(g)!=1:ex["injury_no_team_game" if not g else "injury_ambiguous_team_game"]+=1;continue
        gid,phase,source=g[0][3:6]
        prior=recorded.get((gid,player_id))
        if prior=="played":ex["injury_out_but_box_played"]+=1;continue
        if prior is not None:ex["injury_already_in_box"]+=1;continue
        recorded[(gid,player_id)]="injury_out";name=(before[-1:] or after[:1])[0][2]
        added.append((gid,d,season,phase,source,team,player_id,name,r))
    con.executemany("INSERT INTO player_appearance VALUES (?,?,?,?,?,?,?,?,?,?)",((g,d,s,ph,src,t,p,n,"injury_out",None) for g,d,s,ph,src,t,p,n,_ in added))
    con.executemany("INSERT INTO injury_absence VALUES (?,?,?,?,?,?,?,?,?)",((g,p,t,d,r["player"],r["status"],r.get("injury_type") or "",r.get("scraped_at") or "",r["report_file"]) for g,d,_,_,_,t,p,_,r in added))
    ex["injury_out_added"]+=len(added)
    return len(added)

def report(con,asof,source_commit,ingests):
    con.row_factory=sqlite3.Row
    def query(q,args=()):return [dict(r) for r in con.execute(q,args)]
    summary={"version":VERSION,"as_of_exclusive":asof,"source_commit":source_commit,"policy":"DESCRIPTIVE_OUTCOMES_ONLY_NO_LIVE_MODEL_CHANGES",
             "input_files":query("SELECT * FROM source_file ORDER BY filename"),"ingests":ingests,
             "metric_count":{"team":len(TEAM_METRICS),"player":len(PLAYER_METRICS)},
             "counts":{t:con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("team_game","player_game","player_appearance","profile_index","profile_metric","player_consistency","metric_catalog")},
             "coverage_by_season_phase":query("SELECT season,phase,COUNT(DISTINCT game_id) games,COUNT(*) team_rows,COUNT(DISTINCT team_id) teams,MIN(game_date) first_date,MAX(game_date) last_date,SUM(CASE WHEN game_minutes IS NULL THEN 1 ELSE 0 END) missing_duration,SUM(CASE WHEN player_context_complete=0 THEN 1 ELSE 0 END) incomplete_player_context FROM team_game GROUP BY season,phase ORDER BY season,phase"),
             "player_coverage_by_season_phase":query("SELECT season,phase,COUNT(*) player_games,COUNT(DISTINCT player_id) players FROM player_game GROUP BY season,phase ORDER BY season,phase"),
             "appearances":query("SELECT appearance,COUNT(*) n FROM player_appearance GROUP BY appearance ORDER BY appearance"),
             "metric_coverage":{},"current_regular_examples":{}}
    for scope,metrics in (("team",TEAM_METRICS),("player",PLAYER_METRICS)):
        table=scope+"_game";cols=",".join(f"COUNT({m.name}) AS {m.name}" for m in metrics)
        summary["metric_coverage"][scope]=query(f"SELECT season,phase,COUNT(*) AS rows,{cols} FROM {table} GROUP BY season,phase ORDER BY season,phase")
    current=season_start(asof)
    for scope,metric in (("team","net_rating"),("team","off_rating"),("player","pts_pg"),("player","ts_pct"),("player","ast_pm")):
        summary["current_regular_examples"][metric]=query("""SELECT i.team,i.player,i.games,i.minutes,m.value,m.observed_games,m.denominator_exposure FROM profile_index i JOIN profile_metric m USING(as_of,scope,season,phase,team_id,player_id,window) WHERE i.scope=? AND i.season=? AND i.phase='regular' AND i.window='season' AND m.metric=? AND i.games>=10 AND (i.scope='team' OR (i.minutes>=100 AND (?<>'ts_pct' OR m.denominator_exposure>=200))) AND m.value IS NOT NULL ORDER BY m.value DESC,i.team_id,i.player_id LIMIT 5""",(scope,current,metric,metric))
    summary["integrity_check"]=con.execute("PRAGMA integrity_check").fetchone()[0]
    return summary

def build(raw,db,asof,source_commit="",years=(2022,2023,2024,2025,2026),current_year=2026,injuries=True):
    if not valid_day(asof):raise ValueError("as-of must be exact ISO date")
    if db.exists():raise FileExistsError("Refusing to overwrite existing database; choose a fresh research path")
    if db.resolve().is_relative_to(raw.resolve()) or any(x in {"processed","dashboard","models","history","tracking"} for x in db.resolve().parts):
        raise ValueError("Choose an isolated research database outside raw/production outputs")
    db.parent.mkdir(parents=True,exist_ok=True)
    con=sqlite3.connect(db)
    try:
        team_cols,player_cols=setup(con);seen=set();ingests=[]
        con.executemany("INSERT INTO metadata VALUES (?,?)",(("version",VERSION),("as_of_exclusive",asof),("source_commit",source_commit),("policy","descriptive only; date-filtered latest archive, not immutable first-observed snapshots")))
        for y in years:ingests.append(ingest(con,raw,"hoopr",y,asof,team_cols,player_cols,seen))
        if current_year is not None:ingests.append(ingest(con,raw,"espn_current",current_year,asof,team_cols,player_cols,seen))
        if injuries:
            reports,files,ex=injury_reports(raw,asof)
            con.executemany("INSERT INTO source_file VALUES (?,?,?,?)",(file_info(p) for p in files))
            reconcile_injuries(con,reports,ex)
            con.executemany("INSERT INTO exclusions VALUES (?,?,?)",(("injury_reports",k,v) for k,v in sorted(ex.items())))
            ingests.append({"source":"injury_reports","report_files":len(files),"out_reports":len(reports),"exclusions":dict(ex)})
            con.execute("INSERT INTO metadata VALUES ('injury_reconciliation','OUT reports matched by unique season name and adjacent team appearances; box-score records always win')")
        con.executescript("CREATE INDEX team_game_season ON team_game(season,phase,team_id,game_date); CREATE INDEX player_game_season ON player_game(season,phase,player_id,game_date);")
        con.commit()
        return report(con,asof,source_commit,ingests)
    except Exception:
        con.close()
        db.unlink(missing_ok=True)
        raise
    finally:
        con.close()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--raw",type=Path,default=Path("data/raw"));p.add_argument("--db",type=Path,required=True);p.add_argument("--as-of",required=True)
    p.add_argument("--source-commit",default="");p.add_argument("--hoopr-years",nargs="*",type=int,default=[2022,2023,2024,2025,2026]);p.add_argument("--current-year",type=int,default=2026);p.add_argument("--no-current",action="store_true");p.add_argument("--no-injuries",action="store_true")
    a=p.parse_args()
    print(json.dumps(build(a.raw,a.db,a.as_of,a.source_commit,tuple(a.hoopr_years),None if a.no_current else a.current_year,not a.no_injuries),indent=2,sort_keys=True,allow_nan=False))

if __name__=="__main__":main()
