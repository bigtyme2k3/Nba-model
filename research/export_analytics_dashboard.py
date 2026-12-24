"""Export a *dated descriptive* SQLite warehouse to lazy dashboard JSON assets.

Read-only input, new explicit output directory, no network or model imports.
Run manually; the normal predictions build never regenerates this snapshot.
"""
from __future__ import annotations
import argparse
import gzip
import json
import math
import re
import sqlite3
from collections import defaultdict
from datetime import date
from pathlib import Path

SCHEMA = "NBA_ANALYTICS_DASHBOARD_V1"
WAREHOUSE = "NBA_METRICS_WAREHOUSE_V1_2026_12_23"
WINDOWS = ("season", "last5", "last10")
PHASES = ("regular", "play_in", "postseason")
PLAYER_LOG = ("minutes", "pts", "ast", "reb", "three_pm", "three_pa", "fga", "ts_pct")
TEAM_LOG = ("pts", "opp_pts", "pace48", "off_rating", "def_rating", "net_rating", "efg_pct")
CONSISTENCY = ("minutes", "pts", "ast", "reb", "three_pm", "three_pa", "fga", "fta", "stl", "blk", "tov")

def rounded(v):
    if v is None: return None
    if not isinstance(v,(int,float)) or not math.isfinite(v): raise ValueError("Nonfinite/non-numeric warehouse value")
    return round(v,6)

def write(path,payload):
    # UTF-8 JSON only; consumers render untrusted text using HTML escaping.
    body=(json.dumps(payload,separators=(",",":"),ensure_ascii=False,allow_nan=False)+"\n").encode("utf-8")
    if path.suffix==".gz":
        # Deterministic gzip assets, decoded lazily by the browser.
        with path.open("wb") as raw:
            with gzip.GzipFile(filename="",mode="wb",fileobj=raw,mtime=0,compresslevel=6) as f:f.write(body)
    else:path.write_bytes(body)

def manifest_metadata(con):
    data=dict(con.execute("SELECT key,value FROM metadata"))
    if data.get("version")!=WAREHOUSE:raise ValueError("Unsupported warehouse version")
    asof=data["as_of_exclusive"]
    if date.fromisoformat(asof).isoformat()!=asof:raise ValueError("Invalid warehouse cutoff")
    if not re.fullmatch(r"[0-9a-f]{40}",data.get("source_commit","")):raise ValueError("Expected pinned source commit")
    for table in ("team_game","player_game","player_appearance"):
        if con.execute(f"SELECT 1 FROM {table} WHERE game_date>=? LIMIT 1",(asof,)).fetchone():raise ValueError("Game outside exclusive cutoff")
    if con.execute("SELECT 1 FROM profile_index WHERE as_of<>? OR latest_game_date>=? LIMIT 1",(asof,asof)).fetchone():raise ValueError("Profile cutoff conflict")
    return data

def catalog(con):
    result={}
    for scope in ("player","team"):
        result[scope]=[dict(r) for r in con.execute("SELECT metric,label,formula,unit,estimated FROM metric_catalog WHERE scope=? ORDER BY metric",(scope,))]
        if not result[scope]:raise ValueError("Missing catalog "+scope)
    return result

def key(team_id,player_id):return (str(team_id),str(player_id or ""))
def identifier(scope,team,player):return str(team) if scope=="team" else str(team)+":"+str(player)

def profiles(con,scope,season,phase,defs):
    args=(scope,season,phase)
    names={k["metric"]:i for i,k in enumerate(defs)}
    items={}
    for r in con.execute("SELECT * FROM profile_index WHERE scope=? AND season=? AND phase=? ORDER BY team_id,player_id,window",args):
        k=key(r["team_id"],r["player_id"])
        row=items.setdefault(k,{"id":identifier(scope,*k),"team_id":k[0],"player_id":k[1] or None,
                               "team":r["team"],"name":r["team"] if scope=="team" else r["player"],"windows":{},"recent":[]})
        if r["window"] not in WINDOWS or row["name"]!=(r["team"] if scope=="team" else r["player"]):raise ValueError("Profile identity/window conflict")
        row["windows"][r["window"]]=[r["games"],rounded(r["minutes"]),r["latest_game_date"],[None]*len(names)]
    for r in con.execute("SELECT team_id,player_id,window,metric,value,observed_games,denominator_exposure FROM profile_metric WHERE scope=? AND season=? AND phase=?",args):
        row=items.get(key(r["team_id"],r["player_id"]))
        if row is None or r["window"] not in row["windows"] or r["metric"] not in names:raise ValueError("Orphan metric")
        w=row["windows"][r["window"]];n=r["observed_games"];den=r["denominator_exposure"]
        if n<0 or n>w[0] or (den is not None and den<0):raise ValueError("Impossible metric exposure")
        i=names[r["metric"]]
        if w[3][i] is not None:raise ValueError("Duplicate metric")
        w[3][i]=[rounded(r["value"]),n,rounded(den)]
    for row in items.values():
        if set(row["windows"])!=set(WINDOWS) or any(any(x is None for x in w[3]) for w in row["windows"].values()):raise ValueError("Incomplete catalog/profile")
    # Recent actual game logs (not forecasts), limited to 10 per entity.
    table=scope+"_game";logs=PLAYER_LOG if scope=="player" else TEAM_LOG
    pcol="player_id" if scope=="player" else "'' AS player_id"
    grouping="team_id,player_id" if scope=="player" else "team_id"
    select=f"team_id,{pcol},game_date,game_id,opponent,{','.join(logs)}"
    q=f"SELECT * FROM (SELECT {select},ROW_NUMBER() OVER(PARTITION BY {grouping} ORDER BY game_date DESC,game_id DESC) rn FROM {table} WHERE season=? AND phase=?) WHERE rn<=10 ORDER BY team_id,player_id,game_date,game_id"
    for r in con.execute(q,(season,phase)):
        row=items.get(key(r["team_id"],r["player_id"]))
        if row:row["recent"].append([r["game_date"],r["opponent"],*[rounded(r[k]) for k in logs]])
    if scope=="player":
        for r in con.execute("SELECT team_id,player_id,stat,observed_games,sample_sd,cv,median,iqr FROM player_consistency WHERE season=? AND phase=? AND window='season'",(season,phase)):
            row=items.get(key(r["team_id"],r["player_id"]))
            if row:row.setdefault("consistency",{})[r["stat"]]=[r["observed_games"],*[rounded(r[k]) for k in ("sample_sd","cv","median","iqr")]]
    return list(items.values())

def wowy(con,season,phase):
    """Explicit roster status proxy only; not actual shared floor minutes."""
    games={}
    for r in con.execute("SELECT game_id,game_date,team_id,opponent,pts,opp_pts,poss,opp_poss,player_context_complete FROM team_game WHERE season=? AND phase=? ORDER BY game_date,game_id,team_id",(season,phase)):
        games[(r["game_id"],r["team_id"])]=[r["game_date"],r["game_id"],r["team_id"],r["opponent"],*[rounded(r[k]) for k in ("pts","opp_pts","poss","opp_poss")],r["player_context_complete"],[]]
    sql="""SELECT a.game_id,a.team_id,a.player_id,a.appearance,p.minutes,p.pts,p.ast,p.reb,p.three_pm,p.fga,p.three_pa,p.fta
    FROM player_appearance a LEFT JOIN player_game p USING(game_id,player_id,team_id)
    WHERE a.season=? AND a.phase=? ORDER BY a.game_id,a.team_id,a.player_id"""
    for r in con.execute(sql,(season,phase)):
        g=games.get((r["game_id"],r["team_id"]))
        if g is None:raise ValueError("Orphan appearance")
        status={"played":"P","did_not_play":"D","zero_minutes":"Z","unknown":"U","injury_out":"O"}.get(r["appearance"])
        if status is None:raise ValueError("Unknown appearance state")
        g[-1].append([r["player_id"],status,*[rounded(r[k]) for k in ("minutes","pts","ast","reb","three_pm","fga","three_pa","fta")]])
    return list(games.values())

def export(db,out):
    if out.exists():raise FileExistsError("Use a fresh output directory")
    # Read-only URI avoids mode changes or accidental database creation.
    if not db.is_file():raise FileNotFoundError(db)
    with sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True) as con:
        con.row_factory=sqlite3.Row
        data=manifest_metadata(con);defs=catalog(con)
        parts=[dict(r) for r in con.execute("SELECT season,phase,COUNT(DISTINCT game_id) games,COUNT(*) team_games,MIN(game_date) first_date,MAX(game_date) last_date FROM team_game GROUP BY season,phase ORDER BY season DESC,phase")]
        if not parts:raise ValueError("No accepted games")
        out.mkdir(parents=True,exist_ok=False)
        for p in parts:
            s,ph=p["season"],p["phase"]
            if not isinstance(s,int) or not 1900<s<2200 or ph not in PHASES:raise ValueError("Invalid partition")
            identity={"schema":SCHEMA,"as_of_exclusive":data["as_of_exclusive"],"source_commit":data["source_commit"],"season":s,"phase":ph}
            name=f"{s}-{ph}"
            p["counts"]={}
            for scope in ("player","team"):
                rows=profiles(con,scope,s,ph,defs[scope])
                p["counts"][scope]=len(rows)
                write(out/f"{name}-{scope}.json.gz",{**identity,"scope":scope,"rows":rows})
            games=wowy(con,s,ph)
            if len(games)!=p["team_games"]:raise ValueError("Roster game coverage mismatch")
            write(out/f"{name}-wowy.json.gz",{**identity,"scope":"wowy","games":games})
        manifest={"schema":SCHEMA,"warehouse_version":WAREHOUSE,"as_of_exclusive":data["as_of_exclusive"],"source_commit":data["source_commit"],"latest_game_date":max(p["last_date"] for p in parts),"total_games":sum(p["games"] for p in parts),"metric_count":sum(map(len,defs.values())),"catalog":defs,"partitions":parts,"player_log":PLAYER_LOG,"team_log":TEAM_LOG,"consistency_stats":CONSISTENCY,"policy":"Historical descriptive snapshots only; no live predictions. Date-filtered pinned archive, not first-observed data."}
        write(out/"manifest.json",manifest)
        return manifest

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--db",type=Path,required=True);p.add_argument("--out",type=Path,required=True)
    a=p.parse_args();m=export(a.db,a.out);print(json.dumps({k:m[k] for k in ("schema","as_of_exclusive","latest_game_date","total_games","metric_count")},indent=2))
if __name__=="__main__":main()
