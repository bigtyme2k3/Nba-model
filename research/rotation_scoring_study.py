"""R1 rotation-weighted scoring research. Stdout only, no training or live changes."""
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from minutes_calibration import norm, number, stamp

VERSION="R1_FIXED_2026_12_21"
PROSPECTIVE_FROM="2026-12-22"
WINDOW=10
MAX_MIN=40.
MIN_RECIPIENT=6.
MIN_DATES,MIN_GAMES,MIN_COVERAGE,MIN_GAIN=21,100,.90,.01
SEED,DRAWS=20261221,2000
EASTERN=ZoneInfo("America/New_York")
PHASES=("EARLY","ADJUSTED")
TEAM_FIELDS={"fgm":"field_goals_made","fga":"field_goals_attempted","3pm":"three_point_field_goals_made","3pa":"three_point_field_goals_attempted","ftm":"free_throws_made","fta":"free_throws_attempted","pts":"points","oreb":"offensive_rebounds","tov":"turnovers"}
PLAYER_FIELDS={"fgm":"fg_made","fga":"fg_att","3pm":"threes_made","3pa":"threes_att","ftm":"ft_made","fta":"ft_att","pts":"pts"}
AFFINITY={"G":{"G":1.40,"F":.90,"C":.35},"F":{"G":.90,"F":1.30,"C":.90},"C":{"G":.35,"F":1.,"C":1.50}}
CONTROLS=("v1","baseline","uniform")
MODELS=(*CONTROLS,"rotation")

def mean(x):
    v=list(x);return sum(v)/len(v) if v else None

def iso_day(x):
    try:return date.fromisoformat(x).isoformat()==x
    except (TypeError,ValueError):return False

def days(start,end,period):
    if not iso_day(start) or not iso_day(end) or end<start:raise ValueError("ordered ISO dates required")
    if period=="prospective" and start<PROSPECTIVE_FROM:raise ValueError("prospective starts Dec 22")
    if period=="discovery" and end>=PROSPECTIVE_FROM:raise ValueError("discovery cannot include prospective dates")
    lo,hi=date.fromisoformat(start),date.fromisoformat(end)
    if (hi-lo).days>366:raise ValueError("range too long")
    return [(lo+timedelta(days=i)).isoformat() for i in range((hi-lo).days+1)]

def team_name(r):
    return norm(str(r.get("team_location") or "")+" "+str(r.get("team_name") or ""))

def shot_counts(r,fields):
    c={k:number(r.get(v)) for k,v in fields.items()}
    if any(v is None or v<0 or not v.is_integer() for v in c.values()):return None
    if not (c["3pm"]<=c["3pa"]<=c["fga"] and 0<=c["fgm"]-c["3pm"]<=c["fga"]-c["3pa"]
            and c["ftm"]<=c["fta"] and c["pts"]==2*c["fgm"]+c["3pm"]+c["ftm"]):return None
    c["2pa"],c["2pm"]=c["fga"]-c["3pa"],c["fgm"]-c["3pm"]
    return c

def group_position(s):
    s=str(s or "").upper()
    return next((p for p in ("C","F","G") if p in s),"?")

def final_team_keys(team_rows):
    """Complete final team boxes, regardless of available player-side box data."""
    grouped=defaultdict(list)
    for row in team_rows:
        if row.get("game_id") and iso_day(row.get("game_date")):
            grouped[str(row["game_id"])].append(row)
    keys=[]
    for rs in grouped.values():
        if len(rs)!=2 or {x.get("home_away") for x in rs}!={"home","away"} or len({x["game_date"] for x in rs})!=1:
            continue
        h,a=sorted(rs,key=lambda x:x["home_away"],reverse=True)
        counts=[shot_counts(x,TEAM_FIELDS) for x in (h,a)]
        if not all(counts) or not team_name(h) or not team_name(a) or team_name(h)==team_name(a):
            continue
        if any(c["fga"]-c["oreb"]+c["tov"]+.44*c["fta"]<=0 for c in counts):
            continue
        keys.append((h["game_date"],team_name(h),team_name(a)))
    n=Counter((d,t) for d,h,a in keys for t in (h,a))
    return {k for k in keys if n[k[0],k[1]]==n[k[0],k[2]]==1}

def box_index(team_rows,player_rows):
    """Validate complete paired team/player counts; don't guess unknown participation."""
    teams,players=defaultdict(list),defaultdict(list);bad=Counter()
    for r in team_rows:
        if r.get("game_id") and iso_day(r.get("game_date")):teams[str(r["game_id"])].append(r)
        else:bad["invalid_team_key_rows"]+=1
    for r in player_rows:
        if r.get("game_id") and iso_day(r.get("game_date")) and team_name(r):
            players[str(r["game_id"]),team_name(r)].append(r)
        else:bad["invalid_player_key_rows"]+=1
    staged=[]
    for gid,rs in sorted(teams.items()):
        if len(rs)!=2 or {r.get("home_away") for r in rs}!={"home","away"} or len({r["game_date"] for r in rs})!=1:
            bad["invalid_team_pair"]+=1;continue
        sides={}
        for r in rs:
            t=team_name(r);d=r["game_date"];c=shot_counts(r,TEAM_FIELDS)
            if c is None or not t or t in [b["team"] for b in sides.values()]:break
            poss=c["fga"]-c["oreb"]+c["tov"]+.44*c["fta"]
            if poss<=0:break
            logs=players.get((gid,t),[]);ids=set();played={};valid=True
            for p in logs:
                pid=str(p.get("player_id") or "");nm=norm(p.get("player_name"))
                if not pid or not nm or pid in ids or p["game_date"]!=d or p.get("home_away")!=r["home_away"]:
                    valid=False;break
                ids.add(pid);dnp=str(p.get("did_not_play")).casefold();m=number(p.get("minutes"))
                if dnp=="true":
                    # DNP may have blank counts/minutes; contradictory nonzero counts invalidate.
                    if (m is not None and m!=0) or any(number(p.get(v)) not in (None,0.) for v in PLAYER_FIELDS.values()):
                        valid=False;break
                    continue
                if dnp!="false" or m is None or not 0<=m<=65:
                    valid=False;break
                pc=shot_counts(p,PLAYER_FIELDS)
                if pc is None or (m==0 and any(pc[k] for k in PLAYER_FIELDS)):
                    valid=False;break
                if m>0:played[pid]={"id":pid,"name":nm,"label":p["player_name"],"pos":group_position(p.get("position")),"minutes":m,**pc}
            total_min=sum(p["minutes"] for p in played.values())
            if (not valid or not 235<=total_min<=320 or len(played)<5 or
                any(sum(p[k] for p in played.values())!=c[k] for k in PLAYER_FIELDS)):break
            sides[r["home_away"]]={"team":t,"day":d,"gid":gid,"poss":poss,"counts":c,"players":played,"minutes":total_min}
        if len(sides)!=2:bad["incomplete_or_inconsistent_team_player_box_game"]+=1;continue
        staged.append(sides)
    n=Counter((b["day"],b["team"]) for g in staged for b in g.values())
    pairs={}
    for g in staged:
        h,a=g["home"],g["away"]
        if any(n[b["day"],b["team"]]!=1 for b in g.values()):
            bad["ambiguous_team_day"]+=1;continue
        pairs[h["day"],h["team"],a["team"]]=g
    return pairs,bad

def histories(pairs,cutoff):
    prior=defaultdict(list);last={};ambiguous=set()
    for g in sorted((g for k,g in pairs.items() if k[0]<cutoff),key=lambda g:(g["home"]["day"],g["home"]["gid"])):
        for b,o in ((g["home"],g["away"]),(g["away"],g["home"])):
            prior[b["team"]].append((b,o))
            for pid in b["players"]:
                key=(b["day"],b["team"])
                if pid in last and last[pid][0]==key[0] and last[pid][1]!=key[1]:ambiguous.add(pid)
                if pid not in last or last[pid][0]<key[0]:
                    last[pid]=key
    return prior,last,ambiguous

def rotation_profile(hist,latest,ambiguous,team):
    past=hist.get(team,[])[-WINDOW:]
    if len(past)!=WINDOW:return None
    games=[b for b,_ in past]; recent={g["gid"] for g in games[-3:]};last_gid=games[-1]["gid"]
    per=defaultdict(list)
    for b in games:
        for pid,p in b["players"].items():per[pid].append((b["gid"],p))
    if any(pid in ambiguous for pid in per):return None
    # Restrict to current last-played team, using only earlier appearances.
    per={pid:logs for pid,logs in per.items() if latest.get(pid,(None,None))[1]==team}
    if not per:return None
    minutes=sum(p["minutes"] for logs in per.values() for _,p in logs)
    sums={k:sum(p[k] for logs in per.values() for _,p in logs) for k in ("2pa","2pm","3pa","3pm","fta","ftm")}
    if min(minutes,sums["2pa"],sums["3pa"],sums["fta"])<=0:return None
    pool={}
    for pid,logs in sorted(per.items()):
        m=sum(p["minutes"] for _,p in logs)
        counts={k:sum(p[k] for _,p in logs) for k in sums}
        rates={}
        for a,b,pseudo in (("2pa","2pm",25),("3pa","3pm",25),("fta","ftm",20)):
            rates[a+"_per_min"]=(counts[a]+60*sums[a]/minutes)/(m+60)
            rates[b+"_pct"]=(counts[b]+pseudo*sums[b]/sums[a])/(counts[a]+pseudo)
        p=logs[-1][1]
        pool[pid]={"name":p["name"],"label":p["label"],"pos":p["pos"],"base":240*m/minutes,
                   "recent":any(gid in recent for gid,_ in logs),"previous":any(gid==last_gid for gid,_ in logs),**rates}
    poss=sum(b["poss"] for b,_ in past);oposs=sum(o["poss"] for _,o in past)
    return {"players":pool,"pace":poss/WINDOW,"off_ppp":sum(b["counts"]["pts"] for b,_ in past)/poss,
            "def_ppp":sum(o["counts"]["pts"] for _,o in past)/oposs}

def resolve_out(pool,names):
    if not isinstance(names,list) or any(not isinstance(s,str) or not norm(s) for s in names):return None
    normalized={norm(s) for s in names}
    if len(normalized)!=len(names):return None
    ids=set()
    for nm in sorted(normalized):
        matches=[pid for pid,p in pool.items() if p["name"]==nm]
        if len(matches)!=1:return None
        ids.add(matches[0])
    return ids

def allocate(pool,outs,position_aware):
    base={pid:p["base"] for pid,p in pool.items()};out=sum(base[i] for i in sorted(outs))
    result={i:(0. if i in outs else m) for i,m in base.items()}
    if out<=1e-9:return result
    caps={i:MAX_MIN-m for i,m in base.items() if i not in outs and pool[i]["recent"] and m>=MIN_RECIPIENT and m<MAX_MIN}
    if sum(caps.values())+1e-8<out:return None
    weights={}
    for i,cap in caps.items():
        bonus=(sum(base[j]*AFFINITY.get(pool[j]["pos"],{}).get(pool[i]["pos"],1.) for j in sorted(outs))/out) if position_aware else 1.
        weights[i]=base[i]*cap*bonus
    remaining=out
    active=set(caps)
    # Simultaneous weighted water-fill; deterministic sorted insertion, no sequential absence order.
    while remaining>1e-8 and active:
        total=sum(weights[i] for i in sorted(active))
        if total<=0:break
        granted={i:min(caps[i],remaining*weights[i]/total) for i in sorted(active)}
        used=sum(granted.values())
        if used<=1e-10:break
        for i,v in granted.items():
            result[i]+=v;caps[i]-=v
            if caps[i]<1e-9:active.remove(i)
        remaining-=used
    if remaining>1e-7 or not math.isclose(sum(result.values()),240.,abs_tol=1e-6):return None
    return result

def production(pool,mins,budget=None):
    entries={};raw_budget=0.
    for i,p in pool.items():
        m=mins[i]
        row={"minutes":m}
        for a,b in (("2pa","2pm"),("3pa","3pm"),("fta","ftm")):
            row[a]=m*p[a+"_per_min"]
            row[b]=row[a]*p[b+"_pct"]
        raw_budget+=row["2pa"]+row["3pa"]+.44*row["fta"]
        entries[i]=row
    if raw_budget<=0:return None
    scale=1. if budget is None else budget/raw_budget
    total=defaultdict(float)
    for i,row in entries.items():
        p=pool[i];variance=0.
        for a,b,w in (("2pa","2pm",2),("3pa","3pm",3),("fta","ftm",1)):
            row["raw_"+a]=row[a]
            row[a]*=scale;row[b]*=scale
            variance+=w*w*row[a]*p[b+"_pct"]*(1-p[b+"_pct"])
        row["pts"]=2*row["2pm"]+3*row["3pm"]+row["ftm"];row["fga"]=row["2pa"]+row["3pa"]
        row["conditional_variance"]=variance
        for k,v in row.items():total[k]+=v
    return {"players":entries,"total":dict(total),"raw_shot_equiv":raw_budget,"scaled_shot_equiv":raw_budget*scale,"scale":scale}

def side_forecast(profile,names):
    pool=profile["players"];out=resolve_out(pool,names)
    if out is None:return None,"unmatched_or_ambiguous_out"
    base=production(pool,{i:p["base"] for i,p in pool.items()})
    if base is None:return None,"no_baseline_production"
    alloc=[allocate(pool,out,flag) for flag in (False,True)]
    if any(x is None for x in alloc):return None,"insufficient_recipient_headroom"
    u,r=[production(pool,x,base["scaled_shot_equiv"]) for x in alloc]
    if u is None or r is None:return None,"missing_adjusted_production"
    return {"profile":profile,"out":sorted(out),"new_out":sorted(i for i in out if pool[i]["previous"]),
            "prolonged_out":sorted(i for i in out if not pool[i]["previous"]),
            "vacancy":sum(pool[i]["base"] for i in sorted(out)),"baseline":base,"uniform":u,"rotation":r},None

def game_forecast(h,a,v1):
    pace=(h["profile"]["pace"]+a["profile"]["pace"])/2
    home=pace*(h["profile"]["off_ppp"]+a["profile"]["def_ppp"])/2
    away=pace*(a["profile"]["off_ppp"]+h["profile"]["def_ppp"])/2
    result={"pace":pace,"v1":v1,"baseline":home+away}
    for variant in ("uniform","rotation"):
        deltas=[(s[variant]["total"]["pts"]-s["baseline"]["total"]["pts"])/s["profile"]["pace"]*pace/2 for s in (h,a)]
        result[variant]=result["baseline"]+sum(deltas)
        result[variant+"_team_delta"]=deltas
    return result

def ident(r):return r.get("date"),norm(r.get("home")),norm(r.get("away")),r.get("phase")
def explicit_out(r):
    return (r.get("injury_feed_healthy") is True and all(isinstance(r.get(k),list) and
             all(isinstance(s,str) and norm(s) for s in r[k]) for k in ("home_out","away_out")))

def forecasts(ledger,pairs,dates,final_keys=None):
    counts=Counter(ident(r) for r in ledger);ex=Counter();rows=[];coverage=[];cache={}
    final_keys=set(pairs) if final_keys is None else final_keys
    for d in dates:
        for ph in PHASES:
            rs=[r for r in ledger if r.get("date")==d and r.get("phase")==ph]
            covered={(d,h,a) for r in rs for _,h,a,_ in [ident(r)] if (d,h,a) in final_keys and explicit_out(r) and (r["home_out"] or r["away_out"])}
            final={(d,h,a) for r in rs for _,h,a,_ in [ident(r)] if (d,h,a) in final_keys}
            before=len(rows)
            for r in rs:
                _,h,a,_=ident(r);g,rec,tip=[stamp(r.get(k)) for k in ("prediction_generated_at","recorded_at_utc","tip")]
                if (counts[ident(r)]!=1 or not h or not a or h==a or norm(r.get("game"))!=norm(str(r.get("away"))+" @ "+str(r.get("home")))
                    or not g or not rec or not tip or not g<=rec<tip or tip.astimezone(EASTERN).date().isoformat()!=d):
                    ex["invalid_ledger_record"]+=1;continue
                if not explicit_out(r):ex["missing_healthy_explicit_out_lists"]+=1;continue
                v1=number(r.get("pred_total"))
                if v1 is None or v1<=0:ex["missing_v1"]+=1;continue
                cutoff=min(d,g.astimezone(EASTERN).date().isoformat())
                if cutoff not in cache:cache[cutoff]=histories(pairs,cutoff)
                hist,last,amb=cache[cutoff]
                hp,ap=[rotation_profile(hist,last,amb,t) for t in (h,a)]
                if hp is None or ap is None:ex["missing_prior_rotation_context"]+=1;continue
                hs,he=side_forecast(hp,r["home_out"]);as_,ae=side_forecast(ap,r["away_out"])
                if he or ae:
                    for e in (he,ae):
                        if e:ex[e]+=1
                    ex["game_with_unusable_side"]+=1;continue
                rows.append({"date":d,"phase":ph,"game":r["game"],"home":h,"away":a,"prior_cutoff":cutoff,
                             "generated":r["prediction_generated_at"],"recorded":r["recorded_at_utc"],"tip":r["tip"],
                             "affected":bool(hs["out"] or as_["out"]),"line":number(r.get("market_total")),
                             "sides":{"home":hs,"away":as_},**game_forecast(hs,as_,v1)})
            coverage.append({"date":d,"phase":ph,"ledger_rows":len(rs),"final_box_games":sum(k[0]==d for k in final_keys),
                             "complete_team_player_box_games":sum(k[0]==d for k in pairs),
                             "ledger_covered_final_games":len(final),"affected_ledger_covered_final_games":len(covered),
                             "valid_forecasts":len(rows)-before})
    return rows,ex,coverage

def grade(rows,pairs):
    graded=[]
    for r in rows:
        g=pairs.get((r["date"],r["home"],r["away"]))
        if g is None:continue
        sides={}
        for side in ("home","away"):
            out=g[side];pred=r["sides"][side];actual=out["players"]
            pool=pred["profile"]["players"]
            sides[side]={"actual":{k:out["counts"][k] for k in ("2pa","3pa","fta","fga","pts")},
                         "played_minutes":out["minutes"],"out_actually_played":sum(i in actual for i in pred["out"]),
                         "uncovered_minutes":sum(p["minutes"] for i,p in actual.items() if i not in pool),
                         "uncovered_fga":sum(p["fga"] for i,p in actual.items() if i not in pool),
                         "known_player_actual":{i:{k:actual.get(i,{}).get(k,0.) for k in ("minutes","2pa","3pa","fta","fga","pts","3pm")} for i in pool}}
        graded.append({**r,"actual":sum(s["actual"]["pts"] for s in sides.values()),"outcomes":sides,
                       "overtime":any(s["played_minutes"]>242 for s in sides.values())})
    return graded

def score(pred,actual):
    e=[p-a for p,a in zip(pred,actual)]
    return {"n":len(e),"mae":mean(abs(x) for x in e),"rmse":math.sqrt(mean(x*x for x in e)) if e else None,"bias":mean(e)}

def metric(rows,k):return score([r[k] for r in rows],[r["actual"] for r in rows])
def ci(rows,k):
    by=defaultdict(list)
    for r in rows:by[r["date"]].append(abs(r["rotation"]-r["actual"])-abs(r[k]-r["actual"]))
    b=[(sum(v),len(v)) for _,v in sorted(by.items())]
    delta=mean(x for v in by.values() for x in v)
    if len(b)<2:return {"delta":delta,"ci95":None}
    rng=random.Random(SEED);draw=[]
    for _ in range(DRAWS):
        s=[rng.choice(b) for _ in b];draw.append(sum(v[0] for v in s)/sum(v[1] for v in s))
    draw.sort();return {"delta":delta,"ci95":[draw[50],draw[1949]]}

def team_summary(rows,affected_only=False):
    sides=[(r["sides"][s],r["outcomes"][s]) for r in rows for s in ("home","away")
           if not affected_only or r["sides"][s]["out"]]
    metrics={m:{k:score([p[m]["total"][k] for p,_ in sides],[a["actual"][k] for _,a in sides])
                for k in ("2pa","3pa","fta","fga","pts")} for m in ("baseline","uniform","rotation")}
    player=[(p,a,i) for p,a in sides for i in p["profile"]["players"]]
    player_metrics={m:{k:score([p[m]["players"][i][k] for p,_,i in player],[a["known_player_actual"][i][k] for _,a,i in player])
                       for k in ("minutes","2pa","3pa","fta","fga","pts")} for m in ("baseline","uniform","rotation")}
    groups={}
    for label,sub in (("listed_out",[x for x in player if x[2] in x[0]["out"]]),
                      ("non_out",[x for x in player if x[2] not in x[0]["out"]]),
                      ("non_out_played",[x for x in player if x[2] not in x[0]["out"] and x[1]["known_player_actual"][x[2]]["minutes"]>0])):
        groups[label]={"n":len(sub),"metrics":{m:{k:score([p[m]["players"][i][k] for p,_,i in sub],
                                  [a["known_player_actual"][i][k] for _,a,i in sub])
                       for k in ("minutes","fga","3pa","pts","3pm")} for m in ("baseline","uniform","rotation")}}
    # Hindsight only: scale predicted production by actual played minutes on the same cohort.
    oracle=[(p,a,i) for p,a,i in player if i not in p["out"] and a["known_player_actual"][i]["minutes"]>0
            and p["rotation"]["players"][i]["minutes"]>0]
    oracle_metrics={}
    for k in ("fga","3pa","fta","pts","3pm"):
        observed=[a["known_player_actual"][i][k] for _,a,i in oracle]
        raw=[p["rotation"]["players"][i][k] for p,_,i in oracle]
        scaled=[p["rotation"]["players"][i][k]*a["known_player_actual"][i]["minutes"]/p["rotation"]["players"][i]["minutes"]
                for p,a,i in oracle]
        oracle_metrics[k]={"raw":score(raw,observed),"at_actual_minutes":score(scaled,observed)}
    return {"n_team_games":len(sides),"n_known_players":len(player),"team_metrics":metrics,"player_metrics":player_metrics,
            "player_groups":groups,"actual_minutes_oracle_diagnostic":oracle_metrics,
            "mean_out_minutes":mean(p["vacancy"] for p,_ in sides),
            "new_out_designations":sum(len(p["new_out"]) for p,_ in sides),"prolonged_out_designations":sum(len(p["prolonged_out"]) for p,_ in sides),
            "out_actually_played":sum(a["out_actually_played"] for _,a in sides),
            "mean_uncovered_minutes":mean(a["uncovered_minutes"] for _,a in sides),
            "mean_uncovered_fga":mean(a["uncovered_fga"] for _,a in sides)}
def summarize(rows):
    return {"n":len(rows),"dates":len({r["date"] for r in rows}),"overtime_games":sum(r["overtime"] for r in rows),
            "totals":{m:metric(rows,m) for m in MODELS},"rotation_minus_controls":{m:ci(rows,m) for m in CONTROLS},
            "team_all":team_summary(rows),"affected_teams":team_summary(rows,True)}
def gate(s,coverage,period):
    tot=s["totals"];m=tot["rotation"]["mae"]
    g={k:(tot[k]["mae"]-m)/tot[k]["mae"] if m is not None and tot[k]["mae"] else None for k in CONTROLS}
    covered=sum(r["affected_ledger_covered_final_games"] for r in coverage if r["phase"]=="ADJUSTED")
    frac=s["n"]/covered if covered else None
    team=s["affected_teams"]["team_metrics"]
    checks={"prospective_only":period=="prospective","dates":s["dates"]>=MIN_DATES,"games":s["n"]>=MIN_GAMES,
            "coverage":frac is not None and frac>=MIN_COVERAGE,"mae_gain_vs_all":all(v is not None and v>=MIN_GAIN for v in g.values()),
            "paired_ci_vs_all":all(v["ci95"] and v["ci95"][1]<0 for v in s["rotation_minus_controls"].values()),
            "rmse_not_worse":m is not None and all(tot["rotation"]["rmse"]<=tot[k]["rmse"] for k in CONTROLS),
            "affected_team_points_and_3pa_nonregression":all(team["rotation"][k]["mae"] is not None and team["rotation"][k]["mae"]<=team["baseline"][k]["mae"] for k in ("pts","3pa"))}
    return {"status":"REVIEW_REQUIRED" if all(checks.values()) else "HOLD","checks":checks,"relative_mae_gain":g,"affected_coverage":frac,
            "minimum":{"dates":MIN_DATES,"games":MIN_GAMES,"coverage":MIN_COVERAGE,"gain":MIN_GAIN},"promotion_authorized":False}
def evaluate(ledger,pairs,dates,period,bad,final_keys=None):
    f,ex,c=forecasts(ledger,pairs,dates,final_keys);rows=grade(f,pairs)
    ex["forecast_without_final_box"]=len(f)-len(rows)
    for x in c:
        matched=[r for r in rows if r["date"]==x["date"] and r["phase"]==x["phase"]]
        x["graded"]=len(matched);x["affected_graded"]=sum(r["affected"] for r in matched)
    phases={}
    for p in PHASES:
        rs=[r for r in rows if r["phase"]==p]
        phases[p]={"all":summarize(rs),"affected":summarize([r for r in rs if r["affected"]]),
                   "unaffected":summarize([r for r in rs if not r["affected"]]),
                   "regulation_only":summarize([r for r in rs if r["affected"] and not r["overtime"]])}
    return {"version":VERSION,"policy":"READ_ONLY_RESEARCH_NO_LIVE_CHANGES","period":period,"start":dates[0],"end":dates[-1],
            "prospective_from":PROSPECTIVE_FROM,"box_exclusions":dict(bad),"forecast_exclusions":dict(ex),"coverage":c,
            "by_phase":phases,"review_gate":gate(phases["ADJUSTED"]["affected"],c,period),"rows":rows}
def matched_prop_rows(game_rows, execution_by_day, family, epoch):
    """Same exact generation, selected current-family player forecast comparison."""
    ex=Counter();out=[];games=0
    for r in game_rows:
        if r["phase"]!="ADJUSTED":continue
        if r["date"] not in execution_by_day:
            ex["missing_execution_day_games"]+=1;continue
        gen,tip=stamp(r["generated"]),stamp(r["tip"])
        matching=defaultdict(list)
        for p in execution_by_day[r["date"]]:
            if p.get("date")!=r["date"] or p.get("market")!="PROP" or norm(p.get("game"))!=norm(r["game"]):continue
            if p.get("model_family_id")!=family or p.get("evidence_epoch")!=epoch:
                ex["other_family_or_epoch_rows"]+=1;continue
            if not (stamp(p.get("prediction_generated_at_utc"))==gen==stamp(p.get("execution_generated_at_utc"))
                    and stamp(p.get("commence_time"))==tip and gen and tip and gen<tip):
                ex["nonmatching_timestamp_rows"]+=1;continue
            if norm(p.get("player")):matching[norm(p["player"])].append(p)
        if matching:games+=1
        for name,records in sorted(matching.items()):
            ids=[(s,i) for s in ("home","away") for i,v in r["sides"][s]["profile"]["players"].items() if v["name"]==name]
            if len(ids)!=1:
                ex["unmatched_or_ambiguous_prior_player"]+=1;continue
            s,i=ids[0];pred=r["sides"][s];actual=r["outcomes"][s]["known_player_actual"][i]
            if actual["minutes"]<=0:
                ex["not_played"]+=1;continue
            common={"date":r["date"],"game":r["game"],"player":pred["profile"]["players"][i]["label"],"affected_team":bool(pred["out"])}
            pm={number(x.get("projected_minutes")) for x in records};bm={number(x.get("base_projected_minutes")) for x in records}
            if len(pm)==len(bm)==1 and None not in pm|bm and 0<=next(iter(pm))<=48 and 0<=next(iter(bm))<=48:
                v,b=next(iter(pm)),next(iter(bm))
                out.append({**common,"stat":"MIN","actual":actual["minutes"],"v1":v,"archived_base":b,"m2":b+.25*(v-b),
                            **{m:pred[m]["players"][i]["minutes"] for m in ("baseline","uniform","rotation")}})
            else:ex["invalid_or_conflicting_minutes"]+=1
            for st,key in (("PTS","pts"),("THREES","3pm")):
                selected=[p for p in records if str(p.get("stat","")).upper()==st]
                if not selected:continue
                vals={number(p.get("projection")) for p in selected}
                if len(vals)!=1 or None in vals or next(iter(vals))<0:
                    ex["invalid_or_conflicting_stat"]+=1;continue
                out.append({**common,"stat":st,"actual":actual[key],"v1":next(iter(vals)),
                            **{m:pred[m]["players"][i][key] for m in ("baseline","uniform","rotation")}})
    return out,ex,games

def prop_diagnostic(game_rows,execution_by_day,family,epoch):
    rows,ex,games=matched_prop_rows(game_rows,execution_by_day,family,epoch)
    results={}
    for label,rs in (("all",rows),("affected_teams",[r for r in rows if r["affected_team"]])):
        results[label]={}
        for st in ("MIN","PTS","THREES"):
            sub=[r for r in rs if r["stat"]==st]
            controls=("v1","archived_base","m2","baseline","uniform") if st=="MIN" else ("v1","baseline","uniform")
            results[label][st]={"n":len(sub),"dates":len({r["date"] for r in sub}),
                                "metrics":{k:score([r[k] for r in sub],[r["actual"] for r in sub]) for k in (*controls,"rotation")},
                                "rotation_minus_v1":ci(sub,"v1")}
    return {"family":family,"epoch":epoch,"exact_timestamp_games":games,"exclusions":dict(ex),
            "summary":results,"rows":rows,"status":"EXPLORATORY_CONDITIONAL_PLAYED_SAMPLE"}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--root",default=Path("."),type=Path)
    p.add_argument("--start",required=True);p.add_argument("--end",required=True);p.add_argument("--period",required=True,choices=("discovery","prospective"))
    p.add_argument("--prop-family");p.add_argument("--prop-epoch")
    a=p.parse_args();ds=days(a.start,a.end,a.period)
    if bool(a.prop_family)!=bool(a.prop_epoch):p.error("provide both prop-family and prop-epoch")
    with (a.root/"data/raw/espn_current_team_box_2026.csv").open(newline="",encoding="utf-8") as t,(a.root/"data/raw/espn_current_player_box_2026.csv").open(newline="",encoding="utf-8") as r:
        team_rows=list(csv.DictReader(t));final_keys=final_team_keys(team_rows)
        pairs,bad=box_index(team_rows,csv.DictReader(r))
    ledger=[json.loads(l) for l in (a.root/"data/history/nba_game_predictions.jsonl").read_text().splitlines() if l.strip()]
    result=evaluate(ledger,pairs,ds,a.period,bad,final_keys)
    if a.prop_family:
        execs={}
        for d in ds:
            path=a.root/"data/tracking/execution_daily"/f"{d}.json"
            if path.is_file():
                rows=json.loads(path.read_text()).get("rows",[])
                if isinstance(rows,list):execs[d]=rows
        result["same_timestamp_player_diagnostic"]=prop_diagnostic(result["rows"],execs,a.prop_family,a.prop_epoch)
    print(json.dumps(result,indent=2,allow_nan=False))
if __name__=="__main__":main()
