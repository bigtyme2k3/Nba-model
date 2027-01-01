"""Conservative prior-only teammate-specific usage challenger at frozen M2 minutes.

Uses the explicit trusted local rotation-pair profile producer from PR #79.
No live collector, training, historical feature replacement or publication.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.minutes_prop_replay import (extract, unique_profile_ids, stable_id, summarize,
                                          fixed_quote_probability, STATS, FROZEN_WEIGHT)
from research.usage_prop_replay import extension, run_usage, paired_interval
from minutes_calibration import norm, number, stamp, pretip
from teams import TEAM_ALIASES

POLICY="OFFLINE_FIRST_ABSENCE_USAGE_RESIDUAL_V1"
ARMS=("M1","M2","M2U0","M2H")
MIN_WITH,MIN_WITHOUT,SHRINK=5,3,5.0  # frozen R1 support/shrink convention
CAP=.0325  # half V1's existing .065 usage-bump cap; predeclared, not fitted
RATE_FIELDS=("fga","ast","reb","threes_att","usage_share")
OK_RECIPIENT={"AVAILABLE","PROBABLE","UNLISTED_UNKNOWN"}


def digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def archive_bound(path):
    m=re.fullmatch(r"injuries_(\d{8}T\d{6}Z)(?:_\d+)?\.csv\.gz",Path(path).name)
    return datetime.strptime(m.group(1),"%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)+timedelta(seconds=1) if m else None


def choose_snapshot(paths, cutoff):
    candidates=[(archive_bound(p),p) for p in paths]
    candidates=[(t,p) for t,p in candidates if t is not None and t<=cutoff]
    if not candidates:
        raise ValueError("No eligible immutable injury snapshot at forecast time")
    latest=max(t for t,_ in candidates)
    chosen=[p for t,p in candidates if t==latest]
    if len(chosen)!=1:
        raise ValueError("Ambiguous latest injury archive timestamp")
    return chosen[0],latest


def validate_report(report, forecast, day, bound, hashes):
    generated=stamp(forecast.get("generated"))
    if (report.get("schema")!="rotation_pair_profiles_v1" or report.get("mode")!="OFFLINE_DESCRIPTIVE_ONLY"
        or report.get("date")!=str(day) or stamp(report.get("forecast_generated"))!=generated
        or stamp(report.get("archive_capture_upper_bound"))!=bound or generated is None or bound>generated
        or report.get("input_sha256")!=hashes or report.get("minimum_support")!={"with":MIN_WITH,"without":MIN_WITHOUT}
        or report.get("model_override") is not False or report.get("membership_verified") is not False
        or report.get("availability_verified") is not False or not isinstance(report.get("donors"),list)):
        raise ValueError("Pair evidence provenance/schema mismatch")
    teams={TEAM_ALIASES.get(g[s]["name"]) for g in forecast["games"]
           if pretip(forecast["generated"],g.get("tip")) for s in ("home","away")}
    if None in teams or sorted(teams)!=sorted(report.get("slate_teams",[])):
        raise ValueError("Pair evidence slate scope mismatch")


def prepare_evidence(repo, commit, day, producer, *, evidence_class=None, include_rates=False):
    """Run only an explicitly supplied trusted local project producer.

    Inputs come solely from the identical immutable forecast commit, never from
    today's logs, later snapshots or a retrospective manually supplied report.
    """
    if not re.fullmatch(r"[0-9a-f]{40}",commit):
        raise ValueError("Require full immutable commit SHA")
    producer=Path(producer).resolve()
    if producer.name!="rotation_pair_profiles.py" or not producer.is_file():
        raise ValueError("Provide trusted local PR #79 rotation_pair_profiles.py")
    with tempfile.TemporaryDirectory(prefix="history-usage-") as td:
        root=Path(td)
        forecast_path=extract(repo,commit,f"predictions/pretip_{day}.json",root)
        forecast=json.loads(forecast_path.read_bytes())
        cutoff=stamp(forecast.get("generated"))
        if forecast.get("date")!=str(day) or cutoff is None:
            raise ValueError("Forecast date or timestamp mismatch")
        paths=subprocess.check_output(["git","ls-tree","-r","--name-only",commit,"--",
                                       f"data/raw/injury_snapshots/{day}"],cwd=repo,text=True).splitlines()
        chosen,bound=choose_snapshot(paths,cutoff)
        injuries=extract(repo,commit,chosen,root)
        logs=extract(repo,commit,"data/processed/player_logs.csv",root)
        profiles=extract(repo,commit,"data/processed/player_profiles_latest.csv",root)
        expected={"logs":digest(logs),"forecast":digest(forecast_path),"injury_snapshot":digest(injuries)}
        result=subprocess.run([sys.executable,str(producer),"--logs",str(logs),"--forecast",str(forecast_path),
                               "--injury-snapshot",str(injuries),*(["--opportunity-rates"] if include_rates else [])],cwd=producer.parent,check=True,capture_output=True)
        report=json.loads(result.stdout)
        validate_report(report,forecast,day,bound,expected)
        prior=pd.read_csv(profiles,dtype=str,keep_default_na=False)
        ids=unique_profile_ids(prior)
        by_id={}
        for r in prior.to_dict("records"):
            i=ids.get(r["player"])
            try:
                is_prior=date.fromisoformat(r["last_game_date"])<day
            except (ValueError,TypeError):
                is_prior=False
            if i and TEAM_ALIASES.get(r["team"]) and is_prior:
                by_id[i]={"name":r["player"],"team":TEAM_ALIASES[r["team"]],
                          "minutes":number(r["projected_minutes"])}
        evidence=(evidence_class or Evidence)(report,by_id)
        dependencies={p:digest(producer.parent/p) for p in ("rotation_pair_profiles.py",
            "rotation_intelligence_study.py","minutes_structural_study.py","minutes_calibration.py",
            "build_player_features.py","teams.py","season_filters.py") if (producer.parent/p).is_file()}
        meta={"status":"ARCHIVED_PAIR_EVIDENCE","input_sha256":expected,
              "archive_profile_sha256":digest(profiles),"archive_snapshot":chosen,
              "archive_capture_upper_bound":bound.isoformat(),"producer_sha256":dependencies,
              "report_sha256":hashlib.sha256(result.stdout).hexdigest(),
              "new_out_proxy_count":sum(d.get("status")=="NEW_OUT_PROXY" for d in report["donors"]),
              "pair_count":report.get("new_out_pair_count"),
              "supported_minutes_pairs":report.get("new_out_supported_minutes_pairs")}
        return evidence,meta


def supported_metric(metric, usage=False):
    """Require sufficient finite observations, internally coherent difference."""
    if not isinstance(metric,dict):
        return False
    a,b=metric.get("with_n"),metric.get("without_n")
    if (metric.get("status")!="SUPPORTED" or not isinstance(a,int) or isinstance(a,bool)
        or not isinstance(b,int) or isinstance(b,bool) or a<MIN_WITH or b<MIN_WITHOUT):
        return False
    w,n,d=(number(metric.get(k)) for k in ("with_mean","without_mean","difference"))
    if None in (w,n,d) or not math.isclose(n-w,d,rel_tol=0.,abs_tol=1e-9):
        return False
    if usage and not (0<=w<=1 and 0<=n<=1):
        return False
    return True


def residual_lift(metric,base):
    """Do not re-add a historical absence effect already reflected in base usage."""
    if not supported_metric(metric,usage=True):
        return None
    without=number(metric["without_mean"])
    effect=without-number(metric["with_mean"])
    remaining=without-base
    if effect*remaining<=0:
        return 0.
    support=min(metric["with_n"],metric["without_n"])
    return math.copysign(min(abs(effect),abs(remaining)),effect)*support/(support+SHRINK)


class Evidence:
    def __init__(self,report,prior):
        self.teams=defaultdict(list)
        self.blocked=set()
        seen=set()
        for d in report["donors"]:
            if d.get("status")!="NEW_OUT_PROXY":
                continue
            team,ident=d.get("team"),stable_id(d.get("donor_id"))
            if team not in report["slate_teams"]:
                raise ValueError("Donor outside pair report slate")
            p=prior.get(ident)
            if (not p or p["team"]!=team or norm(p["name"])!=norm(d.get("donor",""))
                or p["minutes"] is None or not 6<=p["minutes"]<=42 or ident in seen):
                self.blocked.add(team)
                continue
            seen.add(ident)
            pairs=defaultdict(list)
            for pair in d.get("pairs",[]):
                pairs[stable_id(pair.get("recipient_id"))].append(pair)
            self.teams[team].append((ident,p["minutes"],pairs))

    def adjustment(self,team,ident,name,base):
        donors=self.teams[team]
        summary={"eligible_donors":len(donors),"supported_donors":0,
                 "rate_support":{k:0 for k in RATE_FIELDS},
                 "history_delta":0.,"history_usage":base}
        def end(status,delta=0.):
            if status in {"DONOR_PROFILE_CONFLICT","AMBIGUOUS_RECIPIENT_PAIR","PAIR_IDENTITY_CONFLICT","RECIPIENT_REPORT_UNCERTAIN_OR_OUT"}:
                summary.update(supported_donors=0,rate_support={k:0 for k in RATE_FIELDS})
            return {**summary,"history_status":status,"history_delta":delta,"history_usage":base+delta}
        if team in self.blocked:
            return end("DONOR_PROFILE_CONFLICT")
        if not donors:
            return end("NO_NEW_OUT_PROXY")
        if not .05<=base<=.42:
            return end("BASE_USAGE_OUTSIDE_INTERVENTION_RANGE")
        if ident in {d[0] for d in donors}:
            return end("RECIPIENT_IS_OUT_DONOR")
        denominator=sum(d[1] for d in donors)
        weighted=0.
        for donor,minutes,pairs in donors:
            matching=pairs.get(ident,[])
            if not matching:
                continue
            if len(matching)!=1:
                return end("AMBIGUOUS_RECIPIENT_PAIR")
            p=matching[0]
            if (p.get("team")!=team or stable_id(p.get("donor_id"))!=donor
                    or norm(p.get("recipient",""))!=norm(name)):
                return end("PAIR_IDENTITY_CONFLICT")
            if p.get("recipient_report_status") not in OK_RECIPIENT:
                return end("RECIPIENT_REPORT_UNCERTAIN_OR_OUT")
            metrics=p.get("contrasts",{}).get("without_first_observed",{}).get("metrics",{})
            for field in RATE_FIELDS:
                if supported_metric(metrics.get(field,{}),usage=field=="usage_share"):
                    rate=[number(metrics[field].get(k)) for k in ("with_per36","without_per36","per36_difference")]
                    if field=="usage_share" or (None not in rate and math.isclose(rate[1]-rate[0],rate[2],abs_tol=1e-9,rel_tol=0.)):
                        summary["rate_support"][field]+=1
            delta=residual_lift(metrics.get("usage_share",{}),base)
            if delta is not None:
                summary["supported_donors"]+=1
                # Unsupported donors contribute zero while remaining in denominator.
                weighted+=minutes/denominator*delta
        if not summary["supported_donors"]:
            return end("INSUFFICIENT_FIRST_ABSENCE_SUPPORT")
        delta=max(-CAP,min(CAP,weighted))
        delta=max(.05-base,min(.42-base,delta))
        return end("ACTIVE" if abs(delta)>1e-9 else "BASELINE_ALREADY_REFLECTS_ABSENCE",delta)


def capture_history(evidence):
    def hook(result,player,row,features,model,quote,calibrate,profile,adjustment):
        r=extension(result,player,row,features,model,quote,calibrate,profile,adjustment)
        if r.get("usage_replay_status")!="MATCHED":
            return r
        base=r["base_usage"]
        info=(evidence.adjustment(r["archive_team"],r["archive_player_id"],r["player"],base)
              if evidence else {"history_status":"NO_VALID_PAIR_EVIDENCE","history_delta":0.,
                                "history_usage":base,"eligible_donors":0,"supported_donors":0,"rate_support":{k:0 for k in RATE_FIELDS}})
        predictions=dict(r["predictions"]);probabilities=dict(r["probabilities"])
        if info["history_status"]=="ACTIVE":
            usage=info["history_usage"]
            candidate={**row,"minutes":r["minutes"]["M2"],"usage":usage,
                       "usage_pace":usage*row["avg_pace"]/99}
            try:
                pred=float(model.predict(pd.DataFrame([candidate],columns=list(features)))[0])
            except (ValueError,TypeError,KeyError,IndexError):
                pred=float("nan")
            if math.isfinite(pred):
                predictions["M2H"]=round(pred,2)
                probabilities["M2H"]=fixed_quote_probability(pred,quote,calibrate)
            else:
                info.update(history_status="COUNTERFACTUAL_FAILED",history_delta=0.,history_usage=base)
        if "M2H" not in predictions:
            predictions["M2H"]=predictions["M2U0"];probabilities["M2H"]=probabilities["M2U0"]
        return {**r,**info,"predictions":predictions,"probabilities":probabilities}
    return hook


def comparison(rows):
    matched=[r for r in rows if r.get("usage_replay_status")=="MATCHED" and "M2H" in r.get("predictions",{})]
    supported=[r for r in matched if r["history_status"] in {"ACTIVE","BASELINE_ALREADY_REFLECTS_ABSENCE"}]
    active=[r for r in matched if r["history_status"]=="ACTIVE"]
    def group(rs):
        unique={(r["date"],r["game"],r["archive_player_id"]):r for r in rs}
        return {"n":len(rs),"player_games":len(unique),
                "changed_prediction_rows":sum(r["predictions"]["M2H"]!=r["predictions"]["M2U0"] for r in rs),
                "mean_delta_percentage_points":100*sum(r["history_delta"] for r in unique.values())/len(unique) if unique else None,
                "by_stat":summarize(rs,arms=ARMS),
                "mae_difference":{s:{a:paired_interval([r for r in rs if r["stat"]==s],"M2H",a)
                                     for a in ("M2U0","M2","M1")} for s in sorted(STATS)}}
    unique={(r["date"],r["game"],r["archive_player_id"]):r for r in matched}
    return {"v1_parity_graded":len(rows),"history_player_game_status_counts":dict(Counter(r["history_status"] for r in unique.values())),
            "first_absence_rate_supported_pair_observations":{k:sum(r["rate_support"][k] for r in unique.values()) for k in RATE_FIELDS},
            "all_matched":group(matched),"supported":group(supported),"active_only":group(active)}


def run_history(repo,commit,day,box_path,scores_path,producer):
    try:
        evidence,meta=prepare_evidence(repo,commit,day,producer)
    except (ValueError,OSError,KeyError,subprocess.CalledProcessError) as exc:
        evidence=None;meta={"status":"NO_VALID_PAIR_EVIDENCE","reason":str(exc) if isinstance(exc,ValueError) else type(exc).__name__}
    original=run_usage(repo,commit,day,box_path,scores_path,capture_extension=capture_history(evidence))
    return {**original,"policy":POLICY,"history_evidence":meta,
            "history_comparison":comparison(original["rows"]),
            "limitations":["Historical first observed nonappearance, not verified injury or causal effect.",
                           "Only usage and dependent usage_pace changed, not rolling rates or M2 minutes.",
                           "Unsupported or ambiguous evidence falls back exactly to baseline usage."]}


def aggregate(reports):
    by_game=defaultdict(list)
    for r in reports:
        if r.get("policy")!=POLICY or r.get("eligible") is not False or r.get("frozen_weight")!=FROZEN_WEIGHT:
            raise ValueError("Invalid historical usage replay report")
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
    return {"policy":POLICY,"eligible":False,"mode":"AGGREGATED_HISTORICAL_USAGE_REPLAY","game_snapshots":len(by_game),
            "excluded_games":dict(excluded),"archive_pair_evidence_status":dict(Counter(r["history_evidence"]["status"] for r in reports)),
            "used_dates":sorted({r["date"] for r in rows}),"history_comparison":comparison(rows)}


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
        result=run_history(a.repo,a.commit,a.date,a.results_box,a.scores,a.pair_producer)
    print(json.dumps(result,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
