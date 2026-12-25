"""Read-only P1 game pace study. No production changes or network."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import argparse
import csv
import json
import math
import random
import sys
import unicodedata
import numpy as np

FIRST = date(2026, 10, 27)
PROSPECTIVE = date(2026, 12, 23)
EAST = ZoneInfo("America/New_York")
ARMS = ("midpoint10", "midpoint5", "schedule35")
DRAWS = 2000

def norm(s):
    return "".join(c for c in unicodedata.normalize("NFKD", str(s or "").casefold()) if c.isalnum()).replace("losangelesclippers", "laclippers")

def stamp(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else None
    except (ValueError, TypeError):
        return None

def num(v):
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (ValueError, TypeError):
        return None

def team(r):
    return norm(r.get("team_location", "") + " " + r.get("team_name", ""))

def parse_side(r):
    v = [num(r.get(k)) for k in ("points","field_goals_attempted","offensive_rebounds","turnovers","free_throws_attempted","field_goals_made","three_point_field_goals_made","free_throws_made","three_point_field_goals_attempted")]
    if None in v or min(v) < 0: return None
    pts, fga, oreb, tov, fta, fgm, thm, ftm, tha = v
    if fgm > fga or thm > min(fgm,tha) or tha > fga or fgm-thm > fga-tha or ftm > fta or pts != 2*fgm+thm+ftm: return None
    p = fga-oreb+tov+.44*fta
    return (pts,p) if p > 0 else None

def index_boxes(rows):
    groups=defaultdict(list); excl=Counter()
    for r in rows:
        try: d=date.fromisoformat(r["game_date"])
        except (KeyError,ValueError,TypeError): excl["invalid_date"]+=1; continue
        if d < FIRST: continue
        if not r.get("game_id"): excl["missing_game_id"]+=1; continue
        groups[(d,r["game_id"])].append(r)
    games=[]; invalid_keys=set()
    for (d,gid),rs in sorted(groups.items()):
        if len(rs)!=2 or {r.get("home_away") for r in rs}!={"away","home"}:
            excl["invalid_pair"]+=1;continue
        a,h=sorted(rs,key=lambda r:r["home_away"])
        an,hn=team(a),team(h)
        key=(d,an+hn)
        av,hv=parse_side(a),parse_side(h)
        if not an or not hn or an==hn or av is None or hv is None:
            excl["invalid_side"]+=1;invalid_keys.add(key);continue
        games.append({"date":d,"gid":gid,"away":an,"home":hn,"ap":av[1],"hp":hv[1],"as":av[0],"hs":hv[0],"pace":(av[1]+hv[1])/2,"key":key})
    counts=Counter(g["key"] for g in games)
    ambiguous={k for k,v in counts.items() if v!=1}|invalid_keys
    excl["ambiguous_game"]+=sum(g["key"] in ambiguous for g in games)
    return [g for g in games if g["key"] not in ambiguous],excl

def cutoff_for(row,day):
    tip,gen,record=(stamp(row.get(k)) for k in ("tip","prediction_generated_at","recorded_at_utc"))
    if not all((tip,gen,record)) or not gen<=record<tip or tip.astimezone(EAST).date()!=day:
        return None
    return min(day,gen.astimezone(EAST).date())

def history_for(games, cutoff, team):
    return [(g["ap"],g["as"],g["hs"],g["hp"]) if g["away"]==team else (g["hp"],g["hs"],g["as"],g["ap"])
            for g in games if g["date"]<cutoff and team in (g["home"],g["away"])]

def mean(vals):
    vals=list(vals);return sum(vals)/len(vals) if vals else None

def midpoint(ah,hh,n):
    if min(len(ah),len(hh))<n:return None
    return (mean(x[0] for x in ah[-n:])+mean(x[0] for x in hh[-n:]))/2

def efficiency(ah,hh):
    a,h=ah[-10:],hh[-10:]
    off=lambda rs:sum(x[1] for x in rs)/sum(x[0] for x in rs)
    allowed=lambda rs:sum(x[2] for x in rs)/sum(x[3] for x in rs)
    return (off(a)+off(h)+allowed(a)+allowed(h))/2

def schedule_fit(games, cutoff):
    past=[g for g in games if cutoff-timedelta(days=35)<=g["date"]<cutoff]
    if len(past)<60:return None
    names=sorted({g[k] for g in past for k in ("away","home")})
    ids={n:i+1 for i,n in enumerate(names)}
    x=np.zeros((len(past),len(names)+1)); y=np.array([g["pace"] for g in past])
    x[:,0]=1
    for j,g in enumerate(past):
        x[j,ids[g["away"]]]=1;x[j,ids[g["home"]]]=1
    reg=np.eye(x.shape[1])*10.;reg[0,0]=0.
    co=np.linalg.solve(x.T@x+reg,x.T@y)
    return float(co[0]),{n:float(co[i]) for n,i in ids.items()}

def forecasts(games,cutoff,a,h,fit):
    ah,hh=history_for(games,cutoff,a),history_for(games,cutoff,h)
    p10=midpoint(ah,hh,10)
    if p10 is None or fit is None or a not in fit[1] or h not in fit[1]: return None
    p5=midpoint(ah,hh,5);p20=midpoint(ah,hh,20)
    p1=fit[0]+fit[1][a]+fit[1][h]
    if p1<=0:return None
    result={"midpoint10":p10,"midpoint5":p5,"schedule35":p1,"ppp":efficiency(ah,hh)}
    if p20 is not None:result.update(midpoint20=p20,blend5_10_20=(p5+p10+p20)/3)
    return result

def metrics(rows,pred,actual):
    er=[r[pred]-r[actual] for r in rows]
    return {"n":len(er),"mae":mean(abs(x) for x in er),"rmse":math.sqrt(mean(x*x for x in er)) if er else None,"bias":mean(er)}

def paired(rows,candidate,control,actual):
    groups=defaultdict(list)
    for r in rows:groups[r["date"]].append(abs(r[candidate]-r[actual])-abs(r[control]-r[actual]))
    b=[(sum(v),len(v)) for _,v in sorted(groups.items())]; rng=random.Random(20261222)
    out={"n":len(rows),"dates":len(b),"delta":mean(x for v in groups.values() for x in v),"ci95":None}
    if len(b)>=2:
        sims=[]
        for _ in range(DRAWS):
            draw=rng.choices(b,k=len(b));sims.append(sum(x[0] for x in draw)/sum(x[1] for x in draw))
        sims.sort();out["ci95"]=[sims[50],sims[1949]]
    return out

def summarize(rows):
    arms=list(ARMS);long=[r for r in rows if "midpoint20" in r]
    def summary(rs,aa):
        return {"n":len(rs),"dates":len({r["date"] for r in rs}),
            "pace":{k:metrics(rs,k,"actual_pace") for k in aa},
            "pace_deltas_vs_10":{k:paired(rs,k,"midpoint10","actual_pace") for k in aa if k!="midpoint10"},
            "total":{k:metrics(rs,k,"actual_total") for k in ("v1","v1_p1","proxy10","proxy_p1")},
            "total_p1_delta":paired(rs,"v1_p1","v1","actual_total"),
            "market":metrics([r for r in rs if r["market"] is not None],"market","actual_total")}
    return {"common":summary(rows,arms),"20_game_common":summary(long,arms+["midpoint20","blend5_10_20"]),
            "vacancy":{k:summary([r for r in rows if r["vacancy_band"]==k],arms) for k in ("under30","30plus","unknown")}}

def run(root,start,end,period):
    if end<start or (period=="prospective" and start<PROSPECTIVE) or (period=="discovery" and end>=PROSPECTIVE):
        raise ValueError("Invalid date window for period")
    with (root/"data/raw/espn_current_team_box_2026.csv").open(newline="") as f:
        games,box_excluded=index_boxes(csv.DictReader(f))
    actuals={g["key"]:g for g in games}
    ledger=[json.loads(x) for x in (root/"data/history/nba_game_predictions.jsonl").read_text().splitlines() if x.strip()]
    selection=[r for r in ledger if r.get("phase")=="ADJUSTED" and start.isoformat()<=r.get("date","")<=end.isoformat()]
    counts=Counter((r["date"],norm(r.get("game"))) for r in selection)
    rows=[];excl=Counter();fit_cache={};coverage=Counter()
    for r in sorted(selection,key=lambda r:(r["date"],r.get("game",""))):
        day=date.fromisoformat(r["date"]);key=(day,norm(r.get("game")))
        if counts[(r["date"],key[1])]!=1:excl["ambiguous_ledger"]+=1;continue
        box=actuals.get(key)
        if box is None:excl["no_valid_final_box"]+=1;continue
        coverage["unique_ledger_with_final_box"]+=1
        cut=cutoff_for(r,day)
        if cut is None:excl["invalid_forecast_timestamp"]+=1;continue
        a,h=norm(r.get("away")),norm(r.get("home"))
        if (a,h)!=(box["away"],box["home"]):excl["identity_mismatch"]+=1;continue
        if cut not in fit_cache:fit_cache[cut]=schedule_fit(games,cut)
        f=forecasts(games,cut,a,h,fit_cache[cut]);v1=num(r.get("pred_total"))
        if f is None or v1 is None or v1<=0:excl["insufficient_history_or_forecast"]+=1;continue
        vac=[num(r.get(k)) for k in ("home_vac_minutes","away_vac_minutes")]
        vb="unknown" if r.get("injury_feed_healthy") is not True or None in vac or min(vac)<0 else ("under30" if sum(vac)<30 else "30plus")
        rows.append({"date":r["date"],"game":r["game"],"cutoff":cut.isoformat(),"actual_pace":box["pace"],"actual_total":box["as"]+box["hs"],**f,"v1":v1,"v1_p1":v1*f["schedule35"]/f["midpoint10"],"proxy10":f["midpoint10"]*f["ppp"],"proxy_p1":f["schedule35"]*f["ppp"],"market":num(r.get("market_total")),"vacancy_band":vb})
    all_summary=summarize(rows)
    c=all_summary["common"]; sm=c["pace"]; tm=c["total"]
    def gain(k1,k0,ms):
        a,b=ms[k1]["mae"],ms[k0]["mae"];return (b-a)/b if a is not None and b else None
    pg=gain("schedule35","midpoint10",sm);tg=gain("v1_p1","v1",tm)
    ratio=len(rows)/coverage["unique_ledger_with_final_box"] if coverage["unique_ledger_with_final_box"] else None
    pc=c["pace_deltas_vs_10"]["schedule35"]["ci95"];tc=c["total_p1_delta"]["ci95"]
    checks={"prospective":period=="prospective","dates":c["dates"]>=21,"rows":len(rows)>=150,"coverage":ratio is not None and ratio>=.9,"pace_mae_gain":pg is not None and pg>=.01,"total_mae_gain":tg is not None and tg>=.01,"pace_ci":pc is not None and pc[1]<0,"total_ci":tc is not None and tc[1]<0,"pace_rmse":len(rows)>0 and sm["schedule35"]["rmse"]<=sm["midpoint10"]["rmse"],"total_rmse":len(rows)>0 and tm["v1_p1"]["rmse"]<=tm["v1"]["rmse"]}
    return {"policy":"P1_FROZEN_2026_12_22_READ_ONLY","start":start.isoformat(),"end":end.isoformat(),"period":period,"prospective_from":PROSPECTIVE.isoformat(),"box_exclusions":dict(box_excluded),"ledger_exclusions":dict(excl),"coverage":{"box_games":sum(start<=g["date"]<=end for g in games),"ledger_rows":len(selection),**coverage,"matched":len(rows),"matched_fraction":ratio},"summary":all_summary,"review":{"status":"HOLD","pace_relative_gain":pg,"total_relative_gain":tg,"checks":checks,"promotion_authorized":False},"rows":rows}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,required=True);p.add_argument("--start",type=date.fromisoformat,required=True);p.add_argument("--end",type=date.fromisoformat,required=True);p.add_argument("--period",choices=("discovery","prospective"),required=True)
    a=p.parse_args();print(json.dumps(run(a.root,a.start,a.end,a.period),indent=2,allow_nan=False))
if __name__=="__main__":main()
