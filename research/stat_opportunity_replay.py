"""Offline stat-specific residual at fixed M2 minutes and baseline usage."""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.history_usage_replay import (Evidence, prepare_evidence, supported_metric,
                                           OK_RECIPIENT, SHRINK)
from research.minutes_prop_replay import STATS, FROZEN_WEIGHT, summarize, fixed_quote_probability, stable_id
from research.usage_prop_replay import extension, run_usage, paired_interval
from minutes_calibration import number, norm, stamp

POLICY="OFFLINE_STAT_SPECIFIC_OPPORTUNITY_V1"
ARMS=("M1","M2","M2U0","M2O")
FIELDS={"PTS":"pts","REB":"reb","AST":"ast","THREES":"threes","PRA":"pra"}
ATTEMPTS={"PTS":"fga","THREES":"threes_att"}
MAX_FRACTION=.10


def valid_rate(metric):
    if not supported_metric(metric):
        return None
    w,n,d=(number(metric.get(k)) for k in ("with_per36","without_per36","per36_difference"))
    if None in (w,n,d) or min(w,n)<0 or not math.isclose(n-w,d,rel_tol=0.,abs_tol=1e-9):
        return None
    return w,n,d,min(metric["with_n"],metric["without_n"])


def rate_residual(metric,base,attempt=None,require_attempt=False):
    """Return distinct support status and prior-only rate delta."""
    r=valid_rate(metric)
    if r is None:
        return "INSUFFICIENT_STAT_SUPPORT",0.
    w,n,effect,support=r
    if require_attempt:
        a=valid_rate(attempt)
        if a is None:
            return "INSUFFICIENT_ATTEMPT_SUPPORT",0.
        if effect*a[2]<=0:
            return "ATTEMPT_DIRECTION_DISAGREEMENT",0.
        support=min(support,a[3])
    remaining=n-base
    if effect*remaining<=0:
        return "BASELINE_ALREADY_REFLECTS_ABSENCE",0.
    return "SUPPORTED",math.copysign(min(abs(effect),abs(remaining)),effect)*support/(support+SHRINK)


class StatEvidence(Evidence):
    def adjustment(self,team,ident,name,stat,base,minutes):
        donors=self.teams.get(team,[])
        empty={"opportunity_delta":0.,"supported_donors":0,"eligible_donors":len(donors),
               "pair_status_counts":{}}
        def reject(status):
            return {**empty,"opportunity_status":status}
        if team in self.blocked:
            return reject("DONOR_PROFILE_CONFLICT")
        if not donors:
            return reject("NO_NEW_OUT_PROXY")
        if ident in {d[0] for d in donors}:
            return reject("RECIPIENT_IS_OUT_DONOR")
        if stat not in FIELDS or number(base) is None or base<=0 or number(minutes) is None or not 0<minutes<=48:
            return reject("INVALID_BASELINE")
        base_rate=36*base/minutes
        if not math.isfinite(base_rate):
            return reject("INVALID_BASELINE")
        weighted=0.; supported=0; statuses=Counter()
        denom=sum(d[1] for d in donors)
        for donor,weight,pairs in donors:
            candidates=pairs.get(ident,[])
            if not candidates:
                statuses["NO_PAIR"]+=1
                continue
            if len(candidates)!=1:
                return reject("AMBIGUOUS_RECIPIENT_PAIR")
            p=candidates[0]
            if (p.get("team")!=team or stable_id(p.get("donor_id"))!=donor
                or norm(p.get("recipient",""))!=norm(name)):
                return reject("PAIR_IDENTITY_CONFLICT")
            if p.get("recipient_report_status") not in OK_RECIPIENT:
                return reject("RECIPIENT_REPORT_UNCERTAIN_OR_OUT")
            metrics=p.get("contrasts",{}).get("without_first_observed",{}).get("metrics",{})
            status,delta=rate_residual(metrics.get(FIELDS[stat]),base_rate,
                                      metrics.get(ATTEMPTS.get(stat)),stat in ATTEMPTS)
            statuses[status]+=1
            if status in {"SUPPORTED","BASELINE_ALREADY_REFLECTS_ABSENCE"}:
                supported+=1
                weighted+=weight/denom*delta
        delta=max(-MAX_FRACTION*base,min(MAX_FRACTION*base,weighted*minutes/36))
        status=("INSUFFICIENT_STAT_OPPORTUNITY_SUPPORT" if not supported else
                "ACTIVE" if abs(delta)>1e-9 else "BASELINE_ALREADY_REFLECTS_ABSENCE")
        return {**empty,"opportunity_status":status,"opportunity_delta":delta,
                "supported_donors":supported,"pair_status_counts":dict(statuses)}


def capture_opportunity(evidence):
    def hook(result,player,row,features,model,quote,calibrate,profile,adjustment):
        r=extension(result,player,row,features,model,quote,calibrate,profile,adjustment)
        if r.get("usage_replay_status")!="MATCHED":
            return r
        preds=dict(r["predictions"]);probs=dict(r["probabilities"])
        preds["M2O"]=preds["M2U0"];probs["M2O"]=probs["M2U0"]
        info={"opportunity_status":"NO_VALID_PAIR_EVIDENCE" if evidence is None else "NO_NEW_OUT_PROXY",
              "opportunity_delta":0.,"supported_donors":0,"eligible_donors":0,"pair_status_counts":{}}
        if evidence is not None:
            # Exact unrounded reference, with precisely the same model input as M2U0.
            usage=r["base_usage"];minutes=r["minutes"]["M2"]
            candidate={**row,"minutes":minutes,"usage":usage,"usage_pace":usage*row["avg_pace"]/99}
            try:
                base=float(model.predict(pd.DataFrame([candidate],columns=list(features)))[0])
                if (not math.isfinite(base) or round(base,2)!=preds["M2U0"]
                        or fixed_quote_probability(base,quote,calibrate)!=probs["M2U0"]):
                    raise ValueError("M2U0 reconstruction mismatch")
                info=evidence.adjustment(r["archive_team"],r["archive_player_id"],r["player"],
                                         r["stat"],base,minutes)
                if info["opportunity_status"]=="ACTIVE":
                    projection=base+info["opportunity_delta"]
                    preds["M2O"]=round(projection,2)
                    probs["M2O"]=fixed_quote_probability(projection,quote,calibrate)
            except (ValueError,TypeError,KeyError,IndexError):
                preds["M2O"]=preds["M2U0"];probs["M2O"]=probs["M2U0"]
                info.update(opportunity_status="COUNTERFACTUAL_FAILED",opportunity_delta=0.,
                            supported_donors=0,pair_status_counts={})
        return {**r,**info,"predictions":preds,"probabilities":probs}
    return hook


def comparison(rows):
    matched=[r for r in rows if r.get("usage_replay_status")=="MATCHED" and "M2O" in r.get("predictions",{})]
    supported=[r for r in matched if r["opportunity_status"] in {"ACTIVE","BASELINE_ALREADY_REFLECTS_ABSENCE"}]
    active=[r for r in matched if r["opportunity_status"]=="ACTIVE"]
    def group(rs):
        return {"n":len(rs),"player_games":len({(r["date"],r["game"],r["archive_player_id"]) for r in rs}),
                "changed_predictions":sum(r["predictions"]["M2O"]!=r["predictions"]["M2U0"] for r in rs),
                "by_stat":summarize(rs,arms=ARMS),
                "mean_delta":{s:sum(r["opportunity_delta"] for r in rs if r["stat"]==s)/max(1,sum(r["stat"]==s for r in rs)) if any(r["stat"]==s for r in rs) else None for s in sorted(STATS)},
                "paired_mae":{s:paired_interval([r for r in rs if r["stat"]==s],"M2O","M2U0") for s in sorted(STATS)}}
    return {"v1_parity_graded":len(rows),
            "stat_status_counts":{s:dict(Counter(r["opportunity_status"] for r in matched if r["stat"]==s)) for s in sorted(STATS)},
            "pair_status_counts":{s:dict(sum((Counter(r["pair_status_counts"]) for r in matched if r["stat"]==s),Counter())) for s in sorted(STATS)},
            "all_matched":group(matched),"supported":group(supported),"active_only":group(active)}


def run_opportunity(repo,commit,day,box_path,scores_path,producer):
    try:
        evidence,meta=prepare_evidence(repo,commit,day,producer,evidence_class=StatEvidence)
    except (ValueError,OSError,KeyError,subprocess.CalledProcessError) as exc:
        evidence=None;meta={"status":"NO_VALID_PAIR_EVIDENCE","reason":str(exc) if isinstance(exc,ValueError) else type(exc).__name__}
    original=run_usage(repo,commit,day,box_path,scores_path,capture_extension=capture_opportunity(evidence))
    return {**original,"policy":POLICY,"opportunity_evidence":meta,"opportunity_comparison":comparison(original["rows"]),
            "limitations":["Historical first observed nonappearance proxy, not causal effect.",
                           "Post-estimator stat residual, not a trained opportunity features model.",
                           "PTS and THREES require attempt direction agreement; no attempt forecast.",
                           "No live or publication authority."]}


def aggregate(reports):
    by_game=defaultdict(list)
    for r in reports:
        if r.get("policy")!=POLICY or r.get("eligible") is not False or r.get("frozen_weight")!=FROZEN_WEIGHT:
            raise ValueError("Invalid opportunity replay report")
        t=stamp(r.get("archive_generated"))
        if t is None:
            raise ValueError("Missing archive timestamp")
        for g in r["game_keys"]:
            by_game[(r["date"],g)].append((t,r))
    rows=[];excluded=Counter()
    for (d,g),rs in sorted(by_game.items()):
        latest=max(t for t,_ in rs)
        selected=[r for t,r in rs if t==latest]
        if len(selected)!=1:
            excluded["AMBIGUOUS_LATEST_GAME"]+=1
            continue
        if selected[0]["mode"]=="REJECTED_ARCHIVE_NO_GRADED_ROWS":
            excluded["LATEST_ARCHIVE_REJECTED"]+=1
        rows.extend(x for x in selected[0]["rows"] if x["date"]==d and x["game"]==g)
    return {"policy":POLICY,"eligible":False,"mode":"AGGREGATED_STAT_OPPORTUNITY_REPLAY","game_snapshots":len(by_game),
            "excluded_games":dict(excluded),"archive_pair_evidence_status":dict(Counter(r["opportunity_evidence"]["status"] for r in reports)),
            "used_dates":sorted({r["date"] for r in rows}),"opportunity_comparison":comparison(rows)}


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
        result=run_opportunity(a.repo,a.commit,a.date,a.results_box,a.scores,a.pair_producer)
    print(json.dumps(result,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
