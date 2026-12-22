"""Read-only postgame error decomposition of existing frozen S2 PTS forecasts.
Actuals enter diagnostics only. Never use components as a forecast or publish evidence."""
import argparse
import itertools
import json
import math
from collections import Counter
from pathlib import Path

SHOTS=(("2pa","2pm",2),("3pa","3pm",3),("fta","ftm",1))
GROUPS=("minutes","attempt_rate","conversion")

def bridge(shot,points):
    actual_minutes=shot["actual_minutes"]
    m2=shot["m2_minutes"]
    if actual_minutes<=0 or m2<=0:return None
    components={k:0. for k in GROUPS}
    for attempts,makes,value in SHOTS:
        n=shot["actual_shots"][attempts]
        a0=shot["attempt_rates"][attempts];a1=n/actual_minutes
        c0=shot["season_conversion"][attempts]
        if c0 is None:
            if n or a0:return None # no prior conversion, cannot attribute new shot type
            c0=0.
        c1=shot["actual_shots"][makes]/n if n else c0
        old=(m2,a0,c0);new=(actual_minutes,a1,c1)
        def total(xs):return math.prod(xs)*value
        for order in itertools.permutations(range(3)):
            v=list(old)
            for i in order:
                before=total(v);v[i]=new[i]
                components[GROUPS[i]]+=(total(v)-before)/6
    components["s2_minus_v1"]=points["m2_season_conversion"]-points["v1"]
    err=points["actual"]-points["v1"]
    if not math.isclose(sum(components.values()),err,abs_tol=1e-7):
        raise ValueError("Components do not reconcile")
    return components

def run(reports):
    observations=[];excluded=0;seen=set()
    for r in reports:
        key=lambda x:(x["date"],x["game_id"],x["player_id"])
        pts={key(p):p for p in r["rows"] if p["stat"]=="PTS"}
        for s in r["shot_rows"]:
            k=key(s)
            if k in seen:raise ValueError("Duplicate player-game")
            seen.add(k)
            p=pts.get(k)
            if not p:raise ValueError("Missing points forecast")
            c=bridge(s,p)
            if c is None:excluded+=1;continue
            observations.append({"date":s["date"],"role":s["role"],"opportunity_up":s["opportunity_up"],"components":c})
    def summarize(rs):
        n=len(rs)
        if not n:return {"n":0}
        names=(*GROUPS,"s2_minus_v1")
        totals={k:sum(abs(r["components"][k]) for r in rs)/n for k in names}
        dominant=Counter(max(names,key=lambda k:abs(r["components"][k])) for r in rs)
        return {"n":n,"dates":len({r["date"] for r in rs}),"mean_absolute_components":totals,"mean_signed_components":{k:sum(r["components"][k] for r in rs)/n for k in names},"dominant_component_counts":dict(dominant)}
    return {"policy":"HINDSIGHT_DIAGNOSTIC_ONLY_NOT_PREDICTION","excluded_unattributable":excluded,"overall":summarize(observations),"by_role":{k:summarize([r for r in observations if r["role"]==k]) for k in sorted({r["role"] or "" for r in observations})},"opportunity_up":summarize([r for r in observations if r["opportunity_up"]]),"daily":{d:summarize([r for r in observations if r["date"]==d]) for d in sorted({r["date"] for r in observations})}}

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("reports",nargs="+",type=Path); a=p.parse_args()
    print(json.dumps(run([json.loads(p.read_text()) for p in a.reports]),indent=2,allow_nan=False))
