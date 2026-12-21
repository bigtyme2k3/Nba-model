"""Read-only M2 player production research; no fit, live artifact, or odds request."""
from __future__ import annotations
import argparse
import csv
import json
import math
import random
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from minutes_calibration import box_index,game_key,norm,number,stamp
from minutes_v2_study import projection

VERSION="SHOOT_REB_M2_FIXED_2026_12_21"
PROSPECTIVE_FROM="2026-12-22"
WINDOW,MIN_HISTORY,MIN_MINUTES=10,5,100
MIN_DATES,MIN_ROWS,MIN_GAIN=14,500,.01
DRAWS,SEED=2000,20261221
EASTERN=ZoneInfo("America/New_York")
SHOOT_ARMS=("v1","m2_v1_rate","base_recent","v1_minutes_recent","m2_recent",
            "base_season_conversion","v1_minutes_season_conversion","m2_season_conversion")
REB_ARMS=SHOOT_ARMS[:5]
CANDIDATES={"PTS":("m2_recent","m2_season_conversion"),"THREES":("m2_recent","m2_season_conversion"),"REB":("m2_recent",)}
ARMS={"PTS":SHOOT_ARMS,"THREES":SHOOT_ARMS,"REB":REB_ARMS}
BASELINE_FOLLOWUP={"THREES":"base_season_conversion","REB":"base_recent"}
SHOT_FIELDS=("fg_made","fg_att","threes_made","threes_att","ft_made","ft_att","pts")
STAT_FIELD={"PTS":"pts","THREES":"threes_made","REB":"reb"}

def mean(x):
    v=list(x);return sum(v)/len(v) if v else None

def calendar(start,end,period):
    a,b=date.fromisoformat(start),date.fromisoformat(end)
    if a.isoformat()!=start or b.isoformat()!=end or b<a or (b-a).days>119:raise ValueError("ordered ISO dates, <=120 days")
    if period=="prospective" and start<PROSPECTIVE_FROM:raise ValueError("prospective begins Dec 22")
    if period=="discovery" and end>=PROSPECTIVE_FROM:raise ValueError("discovery cannot include prospective dates")
    return [(a+timedelta(days=i)).isoformat() for i in range((b-a).days+1)]

def team_name(r):return norm(str(r.get("team_location") or "")+" "+str(r.get("team_name") or ""))

def played(r):
    m=number(r.get("minutes"))
    return m is not None and m>0 and str(r.get("did_not_play","")).casefold()=="false"

def counts(r):
    c={k:number(r.get(k)) for k in SHOT_FIELDS}
    if any(v is None or v<0 or not v.is_integer() for v in c.values()):return None
    fg,fga,three,three_a,ft,fta,pts=[c[k] for k in SHOT_FIELDS]
    if not (three<=three_a<=fga and 0<=fg-three<=fga-three_a and ft<=fta and pts==2*fg+three+ft):return None
    return {"2pa":fga-three_a,"2pm":fg-three,"3pa":three_a,"3pm":three,"fta":fta,"ftm":ft,"fga":fga,"pts":pts}

def index_history(rows):
    history=defaultdict(list);actual={};name_ids=defaultdict(set);player_days=set()
    for r in rows:
        day=str(r.get("game_date") or "");gid=str(r.get("game_id") or "");pid=str(r.get("player_id") or "")
        if not day or date.fromisoformat(day).isoformat()!=day or not gid or not pid or (gid,pid) in actual:
            raise ValueError("missing/duplicate historical game/player identity")
        actual[gid,pid]=r
        if played(r):
            if (pid,day) in player_days:raise ValueError("ambiguous historical player/date")
            player_days.add((pid,day))
            history[pid].append(r);name_ids[norm(r.get("player_name"))].add(pid)
    for v in history.values():v.sort(key=lambda r:(r["game_date"],str(r["game_id"])))
    return history,actual,name_ids

def historical_player(history,pid,cutoff,team,player_name,game):
    prior=[r for r in history.get(pid,[]) if r["game_date"]<cutoff]
    if not prior:return None
    latest=prior[-1]
    last_date=latest["game_date"]
    if len({team_name(r) for r in prior if r["game_date"]==last_date})!=1:return None
    if team_name(latest)!=team or norm(latest.get("player_name"))!=norm(player_name):return None
    # Match known pregame team against the actual archived matchup, not a new team chosen after result.
    sides=str(game).split(" @ ")
    if len(sides)!=2 or team not in {norm(s) for s in sides}:return None
    return [r for r in prior if team_name(r)==team]

def conversion(pool,made,att):
    return pool[made]/pool[att] if pool[att]>0 else None

def rates(prior):
    recent=prior[-WINDOW:]
    if len(recent)<MIN_HISTORY:return None
    minutes=[number(r.get("minutes")) for r in recent]
    if any(m is None or m<=0 for m in minutes) or sum(minutes)<MIN_MINUTES:return None
    m=sum(minutes);result={"history_games":len(recent),"history_minutes":m,"season_games":len(prior)}
    rebs=[number(r.get("reb")) for r in recent]
    if all(x is not None and x>=0 and x.is_integer() for x in rebs):result["reb_rate"]=sum(rebs)/m
    cc=[counts(r) for r in prior]
    # On the shared S1/S2 cohort, validate all season shot rows, even older ones.
    if any(c is None for c in cc):return result
    def pooled(cs):return {k:sum(c[k] for c in cs) for k in cc[0]}
    s,l=pooled(cc[-len(recent):]),pooled(cc)
    attempts={k:s[k]/m for k in ("2pa","3pa","fta")}
    attempts["fga"]=attempts["2pa"]+attempts["3pa"]
    cr,cl={},{}
    for a,b in (("2pa","2pm"),("3pa","3pm"),("fta","ftm")):
        cr[a]=conversion(s,b,a);cl[a]=conversion(l,b,a)
    def points_per_min(c):
        return sum(w*attempts[k]*c[k] for k,w in (("2pa",2),("3pa",3),("fta",1)) if c[k] is not None)
    result.update({"attempt_rates":attempts,"recent_conversion":cr,"season_conversion":cl,
                   "recent_pts":points_per_min(cr),"season_pts":points_per_min(cl),
                   "recent_threes":attempts["3pa"]*cr["3pa"] if cr["3pa"] is not None else 0.,
                   "season_threes":attempts["3pa"]*cl["3pa"] if cl["3pa"] is not None else 0.})
    assert math.isclose(result["recent_pts"],s["pts"]/m,abs_tol=1e-10)
    assert math.isclose(result["recent_threes"],s["3pm"]/m,abs_tol=1e-10)
    return result

def latest_snapshots(rows,day,family,epoch):
    groups=defaultdict(list);excluded=Counter()
    for r in rows:
        if r.get("date")!=day or r.get("market")!="PROP":continue
        gen,exe,tip=[stamp(r.get(k)) for k in ("prediction_generated_at_utc","execution_generated_at_utc","commence_time")]
        key=game_key(r.get("game"),r.get("player"))
        if not all(key) or not gen or not exe or not tip or not gen<=exe<tip or tip.astimezone(EASTERN).date().isoformat()!=day:
            excluded["invalid_identity_or_pretip_timestamp_rows"]+=1;continue
        groups[key].append((exe,gen,tip,r))
    result={}
    for key,observations in sorted(groups.items()):
        newest=max(t for t,_,_,_ in observations)
        recent=[(g,t,r) for x,g,t,r in observations if x==newest]
        rs=[r for _,_,r in recent]
        if {r.get("model_family_id") for r in rs}!={family} or {r.get("evidence_epoch") for r in rs}!={epoch}:
            excluded["latest_snapshot_other_or_conflicting_family_epoch"]+=1;continue
        # A conflicting timestamp, tip or artifact is not a valid synchronized snapshot.
        if len({g for g,_,_ in recent})!=1 or len({t for _,t,_ in recent})!=1 or len({r.get("model_artifact_id") for r in rs})!=1:
            excluded["conflicting_snapshot_identity"]+=1;continue
        bases={number(r.get("base_projected_minutes")) for r in rs};mins={number(r.get("projected_minutes")) for r in rs}
        if len(bases)!=1 or len(mins)!=1 or None in bases|mins or not 0<=next(iter(bases))<=48 or not 0<next(iter(mins))<=48:
            excluded["invalid_or_conflicting_minutes"]+=1;continue
        base,adj=next(iter(bases)),next(iter(mins))
        gen,tip,_=recent[0]
        stats={}
        for stat in CANDIDATES:
            selected=[r for r in rs if str(r.get("stat","")).upper()==stat]
            if not selected:
                excluded["missing_stat_"+stat]+=1;continue
            projs={number(r.get("projection")) for r in selected}
            if len(projs)!=1 or None in projs or next(iter(projs))<0:
                excluded["conflicting_invalid_stat_"+stat]+=1;continue
            stats[stat]=next(iter(projs))
        if not stats:continue
        roles={r.get("projected_role") for r in rs}
        result[key]={"game":rs[0]["game"],"player":rs[0]["player"],"generated":gen.isoformat(),"execution":newest.isoformat(),"tip":tip.isoformat(),
                     "base":base,"projected":adj,"m2":projection({"base":base,"projected":adj},.25),"stats":stats,
                     "role":next(iter(roles)) if len(roles)==1 else None,
                     "cutoff":min(day,gen.astimezone(EASTERN).date().isoformat())}
    return result,excluded,len(groups)

def match_final(box,full):
    if not box or not full or not played(box) or not played(full):return False
    fields=("game_id","player_id","game_date","team_abbr","home_away")
    if any(str(box.get(k) or "")!=str(full.get(k) or "") for k in fields):return False
    if team_name(box)!=team_name(full) or norm(box.get("player_name"))!=norm(full.get("player_name")):return False
    return number(box.get("minutes"))==number(full.get("minutes"))

def actual_for_stat(box,full,stat):
    k=STAT_FIELD[stat];v=number(box.get(k))
    if v is None or v<0 or not v.is_integer() or v!=number(full.get(k)):return None
    if stat in ("PTS","THREES"):
        c,f=counts(box),counts(full)
        if c is None or c!=f:return None
    return v

def arm_values(snap,stat,rate):
    v1=snap["stats"][stat];base,v1m,m2=snap["base"],snap["projected"],snap["m2"]
    if stat=="REB":
        if "reb_rate" not in rate:return None
        recent=rate["reb_rate"]
    else:
        field="pts" if stat=="PTS" else "threes"
        if "recent_"+field not in rate:return None
        recent=rate["recent_"+field]
    result={"v1":v1,"m2_v1_rate":m2*v1/v1m,"base_recent":base*recent,
            "v1_minutes_recent":v1m*recent,"m2_recent":m2*recent}
    if stat!="REB":
        stable=rate["season_"+field]
        result.update({"base_season_conversion":base*stable,"v1_minutes_season_conversion":v1m*stable,
                       "m2_season_conversion":m2*stable})
    return result

def evaluate_day(day,dated,exec_rows,history,full,name_ids,family,epoch):
    snaps,ex,seen=latest_snapshots(exec_rows,day,family,epoch)
    boxes=box_index(dated,day);rows=[];diagnostic=[]
    for key,snap in snaps.items():
        box=boxes.get(key)
        if not box or not played(box):ex["missing_ambiguous_or_not_played_box"]+=1;continue
        gid,pid=str(box.get("game_id") or ""),str(box.get("player_id") or "")
        f=full.get((gid,pid))
        if not match_final(box,f):ex["missing_or_conflicting_full_archive_identity"]+=1;continue
        # Name ambiguity is judged using strictly prior histories, not future appearances.
        possible={i for i in name_ids.get(key[1],set()) if any(x["game_date"]<snap["cutoff"] and norm(x.get("player_name"))==key[1] for x in history[i])}
        if possible!={pid}:ex["ambiguous_or_missing_prior_name"]+=1;continue
        prior=historical_player(history,pid,snap["cutoff"],team_name(box),snap["player"],snap["game"])
        if prior is None:ex["prior_identity_or_team_mismatch"]+=1;continue
        rate=rates(prior)
        if rate is None:ex["insufficient_prior_games_minutes"]+=1;continue
        common={"date":day,"game":snap["game"],"player":snap["player"],"player_id":pid,"game_id":gid,
                "team":team_name(box),"role":snap["role"],"opportunity_up":snap["projected"]>snap["base"]+.01,
                "generated":snap["generated"],"execution":snap["execution"],"tip":snap["tip"],"prior_cutoff":snap["cutoff"],
                "base_minutes":snap["base"],"v1_minutes":snap["projected"],"m2_minutes":snap["m2"],"actual_minutes":number(box["minutes"]),
                "history_games":rate["history_games"],"history_minutes":rate["history_minutes"],"season_games":rate["season_games"]}
        for stat in snap["stats"]:
            actual=actual_for_stat(box,f,stat);arms=arm_values(snap,stat,rate)
            if actual is None:ex["invalid_or_conflicting_actual_"+stat]+=1;continue
            if arms is None:ex["missing_valid_prior_rate_"+stat]+=1;continue
            rows.append({**common,"stat":stat,"actual":actual,**arms})
            if stat=="PTS":
                c=counts(box);attempts=rate["attempt_rates"]
                diagnostic.append({**common,"actual_shots":c,"attempt_rates":attempts,"recent_conversion":rate["recent_conversion"],"season_conversion":rate["season_conversion"],
                                   "base_attempts":{k:snap["base"]*v for k,v in attempts.items()},
                                   "v1_minutes_attempts":{k:snap["projected"]*v for k,v in attempts.items()},
                                   "m2_attempts":{k:snap["m2"]*v for k,v in attempts.items()}})
    return rows,diagnostic,{"date":day,"status":"GRADED" if rows else "NO_ELIGIBLE_ROWS","player_snapshots_seen":seen,
                            "valid_snapshots":len(snaps),"matched":dict(Counter(r["stat"] for r in rows)),"exclusions":dict(ex)}

def metrics(rows,key):
    errors=[r[key]-r["actual"] for r in rows]
    return {"n":len(errors),"mae":mean(abs(x) for x in errors),"rmse":math.sqrt(mean(x*x for x in errors)) if errors else None,"bias":mean(errors)}

def interval(rows,candidate,control):
    b=defaultdict(list)
    for r in rows:b[r["date"]].append(abs(r[candidate]-r["actual"])-abs(r[control]-r["actual"]))
    blocks=[(sum(v),len(v)) for _,v in sorted(b.items())]
    diff=mean(x for v in b.values() for x in v)
    if len(blocks)<2:return {"delta":diff,"ci95":None,"dates":len(blocks),"n":len(rows)}
    rng=random.Random(SEED);draw=[]
    for _ in range(DRAWS):
        s=[rng.choice(blocks) for _ in blocks];draw.append(sum(v[0] for v in s)/sum(v[1] for v in s))
    draw.sort();return {"delta":diff,"ci95":[draw[50],draw[1949]],"dates":len(blocks),"n":len(rows)}

def summarize(rows,stat):
    arms=ARMS[stat]
    return {"n":len(rows),"dates":len({r["date"] for r in rows}),"metrics":{a:metrics(rows,a) for a in arms},
            "paired":{c:{k:interval(rows,c,k) for k in arms if k!=c} for c in CANDIDATES[stat]}}

def gate(s,stat,candidate,period):
    m=s["metrics"];cm=m[candidate];controls=[a for a in ARMS[stat] if a!=candidate]
    gains={a:(m[a]["mae"]-cm["mae"])/m[a]["mae"] if m[a]["mae"] and cm["mae"] is not None else None for a in controls}
    checks={"prospective_only":period=="prospective","min_dates":s["dates"]>=MIN_DATES,"min_rows":s["n"]>=MIN_ROWS,
            "mae_gain_vs_every_control":all(g is not None and g>=MIN_GAIN for g in gains.values()),
            "paired_ci_below_zero_vs_every_control":all(v["ci95"] is not None and v["ci95"][1]<0 for v in s["paired"][candidate].values()),
            "rmse_no_worse":cm["rmse"] is not None and all(cm["rmse"]<=m[a]["rmse"] for a in controls)}
    return {"status":"REVIEW_REQUIRED" if all(checks.values()) else "HOLD","checks":checks,"gains":gains,
            "minimum":{"dates":MIN_DATES,"rows":MIN_ROWS,"relative_mae_gain":MIN_GAIN},"promotion_authorized":False}

def diagnostic_summary(rows):
    attempts={}
    for k in ("2pa","3pa","fta","fga"):
        attempts[k]={}
        for arm in ("base_attempts","v1_minutes_attempts","m2_attempts"):
            rs=[{"actual":r["actual_shots"][k],"forecast":r[arm][k]} for r in rows]
            attempts[k][arm]=metrics(rs,"forecast")
    conversion_scores={}
    for a,b in (("2pa","2pm"),("3pa","3pm"),("fta","ftm")):
        loss={"recent":0.,"season":0.};n=0;skipped=0
        for r in rows:
            rn,sn=r["recent_conversion"][a],r["season_conversion"][a]
            aa,mm=r["actual_shots"][a],r["actual_shots"][b]
            if rn is None or sn is None:skipped+=aa;continue
            n+=aa
            for label,p in (("recent",rn),("season",sn)):
                p=min(max(p,1e-12),1-1e-12);loss[label]-=mm*math.log(p)+(aa-mm)*math.log1p(-p)
        conversion_scores[a]={"attempts_compared":n,"attempts_without_prior_conversion":skipped,
                               "log_loss":{k:v/n if n else None for k,v in loss.items()}}
    return {"n":len(rows),"shot_attempt_mae_comparison":attempts,"shot_conversion_logloss":conversion_scores}

def run(root,days,period,family,epoch):
    with (root/"data/raw/espn_current_player_box_2026.csv").open(newline="",encoding="utf-8") as f:
        history,full,names=index_history(csv.DictReader(f))
    rows=[];diag=[];coverage=[]
    for day in days:
        box=root/"data/raw"/f"result_player_box_{day}.csv";exe=root/"data/tracking/execution_daily"/f"{day}.json"
        if not box.is_file() or not exe.is_file():
            coverage.append({"date":day,"status":"MISSING_INPUT","missing":[p.name for p in (box,exe) if not p.is_file()]});continue
        with box.open(newline="",encoding="utf-8") as f:
            r,d,c=evaluate_day(day,list(csv.DictReader(f)),json.loads(exe.read_text())["rows"],history,full,names,family,epoch)
        rows.extend(r);diag.extend(d);coverage.append(c)
    summary={};gates={};followup={};daily={}
    for stat in CANDIDATES:
        rs=[r for r in rows if r["stat"]==stat]
        scopes={"overall":rs,"opportunity_up":[r for r in rs if r["opportunity_up"]],
                "starters":[r for r in rs if r["role"]=="STARTER"],"bench":[r for r in rs if r["role"]=="BENCH"]}
        summary[stat]={k:summarize(v,stat) for k,v in scopes.items()}
        daily[stat]={d:{a:metrics(sub,a) for a in ARMS[stat]} for d in days
                     if (sub:=[r for r in rs if r["date"]==d])}
        gates[stat]={c:gate(summary[stat]["overall"],stat,c,period) for c in CANDIDATES[stat]}
        if stat in BASELINE_FOLLOWUP:
            c=BASELINE_FOLLOWUP[stat];overall=summary[stat]["overall"]
            paired={k:interval(rs,c,k) for k in ARMS[stat] if k!=c}
            followup[stat]={"candidate":c,"registration":"DESIGNATED_AFTER_DISCOVERY_2026_12_21",
                            "paired":paired,"gate":gate({**overall,"paired":{c:paired}},stat,c,period)}
    return {"version":VERSION,"policy":"READ_ONLY_RESEARCH_NO_LIVE_CHANGES","period":period,"start":days[0],"end":days[-1],
            "prospective_from":PROSPECTIVE_FROM,"family":family,"epoch":epoch,"coverage":coverage,"summary":summary,
            "review_gates":gates,"baseline_followup":followup,"daily":daily,"shot_diagnostics":diagnostic_summary(diag),"rows":rows,"shot_rows":diag}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--root",type=Path,default=Path("."))
    p.add_argument("--start",required=True);p.add_argument("--end",required=True);p.add_argument("--period",required=True,choices=("discovery","prospective"))
    p.add_argument("--family",required=True);p.add_argument("--epoch",required=True)
    a=p.parse_args()
    if not a.family or not a.epoch:p.error("explicit nonempty family/epoch required")
    print(json.dumps(run(a.root,calendar(a.start,a.end,a.period),a.period,a.family,a.epoch),indent=2,allow_nan=False))
if __name__=="__main__":main()
