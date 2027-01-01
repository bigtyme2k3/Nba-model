"""Offline elementary opportunity rate validation on archived played cohorts."""
from __future__ import annotations

import argparse
import csv
import json
import math
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from minutes_calibration import box_index, game_key, norm, number, stamp, truth
from research.history_usage_replay import Evidence, prepare_evidence, OK_RECIPIENT, SHRINK
from research.stat_opportunity_replay import valid_rate
from research.minutes_prop_replay import stable_id, FROZEN_WEIGHT
from research.usage_prop_replay import run_usage, paired_interval
from teams import TEAM_ALIASES

POLICY="OFFLINE_OPPORTUNITY_RATE_WINDOWS_V1"
FIELDS={"fga":"fg_att","threes_att":"threes_att","fta":"ft_att","ast":"ast","reb":"reb"}
WINDOWS=(5,10,20)
ARMS=("R5","R10","R20","R10H")
MAX_FRACTION=.10


def get_rate(w,n,field,day):
    if not isinstance(w,dict) or type(w.get("n")) is not int or w["n"]!=n:
        return None
    exposure=number(w.get("minutes"))
    try:
        prior=date.fromisoformat(w["last_game_date"])<day
    except (ValueError,TypeError,KeyError):
        return None
    r=number(w.get("per36",{}).get(field))
    if not prior or exposure is None or not 0<exposure<=73*n or r is None or r<0:
        return None
    if field in {"fga","threes_att"}:
        total=number(w["per36"].get("fga"));three=number(w["per36"].get("threes_att"))
        if total is not None and three is not None and three>total:
            return None
    return r


class RateEvidence(Evidence):
    def __init__(self,report,prior):
        super().__init__(report,prior)
        self.day=date.fromisoformat(report["date"])
        rates=report.get("recent_opportunity_rates",{})
        if (rates.get("schema")!="prior_rate_windows_v1" or rates.get("windows")!=list(WINDOWS)
                or rates.get("fields")!=list(FIELDS) or not isinstance(rates.get("players"),list)):
            raise ValueError("Missing or incompatible prior rate windows")
        self.rate_profiles={}
        seen=set()
        for r in rates["players"]:
            i=stable_id(r.get("player_id"))
            if i in seen:
                self.rate_profiles.pop(i,None)
                continue
            seen.add(i)
            p=prior.get(i)
            if (p and r["team"]==p["team"] and norm(r["player"])==norm(p["name"])
                    and r["team"] in report["slate_teams"] and isinstance(r.get("windows"),dict)):
                self.rate_profiles[i]=r

    def forecasts(self,team,ident,name,field):
        p=self.rate_profiles.get(ident)
        if not p or p["team"]!=team or norm(p["player"])!=norm(name):
            return {}, "NO_MATCHED_RATE_PROFILE",0
        out={}
        for n in WINDOWS:
            r=get_rate(p["windows"].get(str(n)),n,field,self.day)
            if r is not None:
                out[f"R{n}"]=r
        if "R10" not in out:
            return out,"NO_R10_REFERENCE",0
        base=out["R10"];out["R10H"]=base
        donors=self.teams.get(team,[])
        if team in self.blocked:
            return out,"DONOR_PROFILE_CONFLICT",0
        if not donors:
            return out,"NO_NEW_OUT_PROXY",0
        if ident in {d[0] for d in donors}:
            return out,"RECIPIENT_IS_OUT_DONOR",0
        denom=sum(d[1] for d in donors);weighted=0.;supported=0
        for donor,weight,pairs in donors:
            matches=pairs.get(ident,[])
            if not matches:
                continue
            if len(matches)!=1:
                return out,"AMBIGUOUS_RECIPIENT_PAIR",0
            p=matches[0]
            if (p.get("team")!=team or stable_id(p.get("donor_id"))!=donor
                    or norm(p.get("recipient",""))!=norm(name)):
                return out,"PAIR_IDENTITY_CONFLICT",0
            if p.get("recipient_report_status") not in OK_RECIPIENT:
                return out,"RECIPIENT_REPORT_UNCERTAIN_OR_OUT",0
            m=valid_rate(p.get("contrasts",{}).get("without_first_observed",{}).get("metrics",{}).get(field))
            if m is None:
                continue
            w,n,effect,s=m
            supported+=1
            remaining=n-base
            if effect*remaining>0:
                weighted+=weight/denom*math.copysign(min(abs(effect),abs(remaining)),effect)*s/(s+SHRINK)
        delta=max(-MAX_FRACTION*base,min(MAX_FRACTION*base,weighted))
        out["R10H"]=base+delta
        return out,("ACTIVE" if abs(delta)>1e-9 else "BASELINE_ALREADY_REFLECTS_ABSENCE"
                    if supported else "INSUFFICIENT_FIRST_ABSENCE_SUPPORT"),supported


def actual_count(b,field):
    value=number(b.get(FIELDS[field]))
    if value is None or value<0 or not value.is_integer():
        return None
    if field in {"fga","threes_att"}:
        total=number(b.get("fg_att"));three=number(b.get("threes_att"))
        if total is not None and three is not None and three>total:
            return None
    return value


def final_boxes(box_path,scores_path,day):
    with Path(scores_path).open(newline="",encoding="utf-8") as f:
        scores=[r for r in csv.DictReader(f) if r.get("game_date")==str(day) and r.get("game_id")]
    counts=Counter(r["game_id"] for r in scores)
    final={r["game_id"] for r in scores if counts[r["game_id"]]==1 and truth(r.get("is_final"))}
    with Path(box_path).open(newline="",encoding="utf-8") as f:
        return box_index([r for r in csv.DictReader(f) if r.get("game_id") in final],str(day))


def build_rows(original,evidence,boxes):
    groups=defaultdict(list)
    for r in original:
        if r.get("usage_replay_status")=="MATCHED":
            groups[(r["date"],r["game"],r["archive_player_id"])].append(r)
    rows=[];excluded=Counter()
    for (d,g,i),rs in groups.items():
        r=rs[0]
        if (len({x["stat"] for x in rs})!=len(rs) or any(x["minutes"]!=r["minutes"]
               or x["archive_team"]!=r["archive_team"] or x["actual_minutes"]!=r["actual_minutes"]
               or norm(x["player"])!=norm(r["player"]) for x in rs)):
            excluded["INCONSISTENT_ARCHIVED_PLAYER_GAME"]+=1
            continue
        b=boxes.get(game_key(g,r["player"]))
        m=number(r["actual_minutes"])
        if (not b or truth(b.get("did_not_play")) or stable_id(b.get("player_id"))!=i
                or TEAM_ALIASES.get((str(b.get("team_location",""))+" "+str(b.get("team_name",""))).strip())!=r["archive_team"]
                or m is None or m<=0 or number(b.get("minutes"))!=m
                or any(x["stat"] in {"AST","REB"} and number(b.get(x["stat"].lower()))!=x["actual"] for x in rs)):
            excluded["RESULT_ID_TEAM_OR_MINUTES_MISMATCH"]+=1
            continue
        for field in FIELDS:
            actual=actual_count(b,field)
            if actual is None:
                excluded["MISSING_OR_INVALID_"+field.upper()]+=1
                continue
            rates,status,support=(evidence.forecasts(r["archive_team"],i,r["player"],field)
                                  if evidence is not None else ({},"NO_VALID_PAIR_EVIDENCE",0))
            oracle={a:rate*m/36 for a,rate in rates.items()}
            projected={a:rate*r["minutes"]["M2"]/36 for a,rate in rates.items()}
            by_minutes={a:rates["R10"]*v/36 for a,v in r["minutes"].items()} if "R10" in rates else {}
            rows.append({"date":d,"game":g,"player_id":i,"player":r["player"],"team":r["archive_team"],
                         "field":field,"actual":actual,"actual_minutes":m,"minutes":r["minutes"],
                         "rate_status":status,"supported_donors":support,"rates_per36":rates,
                         "oracle":oracle,"projected":projected,"r10_by_minutes":by_minutes})
    return rows,dict(excluded)


def metric(rows,key,arm):
    errs=[r[key][arm]-r["actual"] for r in rows]
    exposure=sum(r["actual_minutes"] for r in rows)
    return {"n":len(errs),"mae":sum(map(abs,errs))/len(errs) if errs else None,
            "bias":sum(errs)/len(errs) if errs else None,
            "exposure_weighted_mae_per36":36*sum(map(abs,errs))/exposure if exposure and key=="oracle" else None}


def pairwise(rows,key,a,b):
    matched=[r for r in rows if a in r[key] and b in r[key]]
    return {"candidate":metric(matched,key,a),"reference":metric(matched,key,b),
            "paired":paired_interval([dict(r,predictions=r[key]) for r in matched],a,b)}


def summarize(rows):
    out={}
    for field in FIELDS:
        rs=[r for r in rows if r["field"]==field]
        r10=[r for r in rs if "R10" in r["oracle"]]
        common=[r for r in rs if all(a in r["oracle"] for a in ("R5","R10","R20"))]
        active=[r for r in rs if r["rate_status"]=="ACTIVE"]
        supported=[r for r in rs if r["rate_status"] in {"ACTIVE","BASELINE_ALREADY_REFLECTS_ABSENCE"}]
        out[field]={"eligible_rows":len(rs),"coverage":{a:sum(a in r["oracle"] for r in rs) for a in ARMS},
                    "rate_status_counts":dict(Counter(r["rate_status"] for r in rs)),
                    "r10_oracle":metric(r10,"oracle","R10"),
                    "common_windows_oracle":{a:metric(common,"oracle",a) for a in ("R5","R10","R20")},
                    "common_windows_projected":{a:metric(common,"projected",a) for a in ("R5","R10","R20")},
                    "r10_projected":{a:metric(r10,"r10_by_minutes",a) for a in ("M0","M1","M2")},
                    "r10_m2_minute_component_mae":sum(abs(r["r10_by_minutes"]["M2"]-r["oracle"]["R10"]) for r in r10)/len(r10) if r10 else None,
                    "m2_vs_m1":pairwise(r10,"r10_by_minutes","M2","M1"),
                    "oracle_rate_comparisons":{a:pairwise(rs,"oracle",a,"R10") for a in ("R5","R20","R10H")},
                    "projected_rate_comparisons":{a:pairwise(rs,"projected",a,"R10") for a in ("R5","R20","R10H")},
                    "supported_historical_oracle":pairwise(supported,"oracle","R10H","R10"),
                    "active_historical_oracle":pairwise(active,"oracle","R10H","R10"),
                    "active_historical_projected":pairwise(active,"projected","R10H","R10")}
    return {"player_games":len({(r["date"],r["game"],r["player_id"]) for r in rows}),"rows":len(rows),
            "active_rows":sum(r["rate_status"]=="ACTIVE" for r in rows),
            "active_player_games":len({(r["date"],r["game"],r["player_id"]) for r in rows if r["rate_status"]=="ACTIVE"}),
            "by_field":out}


def run_rates(repo,commit,day,box_path,scores_path,producer):
    try:
        evidence,meta=prepare_evidence(repo,commit,day,producer,evidence_class=RateEvidence,include_rates=True)
    except (ValueError,OSError,KeyError,subprocess.CalledProcessError) as exc:
        evidence=None;meta={"status":"NO_VALID_PAIR_EVIDENCE","reason":str(exc) if isinstance(exc,ValueError) else type(exc).__name__}
    replay=run_usage(repo,commit,day,box_path,scores_path)
    scores=Path(scores_path) if scores_path else Path(box_path).with_name(f"scores_{day}.csv")
    rows,excluded=build_rows(replay["rows"],evidence,final_boxes(box_path,scores,day))
    return {"policy":POLICY,"eligible":False,"mode":replay["mode"],"frozen_weight":FROZEN_WEIGHT,
            "archive_commit":commit,"archive_generated":replay["archive_generated"],"date":str(day),
            "game_keys":replay["game_keys"],"rejection_reason":replay.get("rejection_reason"),
            "v1_parity_matched":replay["parity_matched"],"original_graded":replay["graded"],
            "original_usage_comparison":replay["usage_comparison"],"rate_evidence":meta,
            "excluded_rows":excluded,"rows":rows,"rate_comparison":summarize(rows)}


def aggregate(reports):
    by_game=defaultdict(list)
    for r in reports:
        if r.get("policy")!=POLICY or r.get("eligible") is not False or r.get("frozen_weight")!=FROZEN_WEIGHT:
            raise ValueError("Invalid rate replay report")
        t=stamp(r.get("archive_generated"))
        if t is None:
            raise ValueError("Missing archive timestamp")
        for game in r["game_keys"]:
            by_game[(r["date"],game)].append((t,r))
    rows=[];excluded=Counter()
    for (d,g),xs in sorted(by_game.items()):
        last=max(t for t,_ in xs)
        selected=[r for t,r in xs if t==last]
        if len(selected)!=1:
            excluded["AMBIGUOUS_LATEST_GAME"]+=1
            continue
        if selected[0]["mode"]=="REJECTED_ARCHIVE_NO_GRADED_ROWS":
            excluded["LATEST_ARCHIVE_REJECTED"]+=1
        rows.extend(r for r in selected[0]["rows"] if r["date"]==d and r["game"]==g)
    return {"policy":POLICY,"eligible":False,"mode":"AGGREGATED_OPPORTUNITY_RATE_VALIDATION",
            "game_snapshots":len(by_game),"excluded_games":dict(excluded),
            "archive_rate_evidence_status":dict(Counter(r["rate_evidence"]["status"] for r in reports)),
            "used_dates":sorted({r["date"] for r in rows}),"rate_comparison":summarize(rows)}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path,default=ROOT);p.add_argument("--commit")
    p.add_argument("--date",type=date.fromisoformat);p.add_argument("--results-box",type=Path)
    p.add_argument("--scores",type=Path);p.add_argument("--pair-producer",type=Path)
    p.add_argument("--aggregate",nargs="+",type=Path)
    a=p.parse_args()
    if a.aggregate:
        if a.commit or a.date or a.results_box or a.scores or a.pair_producer:
            p.error("--aggregate is a separate mode")
        result=aggregate([json.loads(f.read_text()) for f in a.aggregate])
    else:
        if not(a.commit and a.date and a.results_box and a.pair_producer):
            p.error("--commit, --date, --results-box and --pair-producer are required")
        result=run_rates(a.repo,a.commit,a.date,a.results_box,a.scores,a.pair_producer)
    print(json.dumps(result,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
