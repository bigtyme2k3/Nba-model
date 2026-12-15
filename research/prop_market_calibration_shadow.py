"""Offline V1 prop-stat calibration challenger; does not publish odds or decisions.

Fit the existing market-anchor shrink estimator separately for each of the five
prop stats, with a pooled estimator on the identical information set. Score
fixed later-date and walk-forward replays against exact no-vig entry probabilities.
Only outcomes whose grading timestamp predates the fit cutoff can enter training.
All outputs are retrospective research; this is not a live forecast publisher.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date
import hashlib
import json
import math
from pathlib import Path
import random
from statistics import fmean
from zoneinfo import ZoneInfo

from calibrate_edges import MIN_GRADED, MIN_CALIBRATION_DATES, fit_prop_price_shrink
from forward_ledger import EVIDENCE_EPOCH
from game_markets import priced_evidence, timestamp

STATS = ("PTS", "REB", "AST", "THREES", "PRA")
BOOKS = {"draftkings", "fanduel", "fanatics"}
ARMS = ("market", "raw", "pooled", "per_stat")
MIN_HOLDOUT_ROWS = 50
MIN_HOLDOUT_DATES = 3
RESEARCH_DATE_DRAWS = 2000
ET = ZoneInfo("America/New_York")
POLICY = "V1_PROP_STAT_MARKET_ANCHOR_SHADOW_REPLAY_ONLY"


def prob_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and 0 < value < 1 else None


def read_rows(lines, family, as_of):
    """Join no future labels; retain known pre-tip inputs even if not yet graded."""
    if not isinstance(family, str) or not family or as_of is None:
        raise ValueError("Explicit active family and timezone-aware as-of required")
    rows, seen, exclusions = [], set(), Counter()
    for line in lines:
        if not line.strip():
            continue
        r = json.loads(line)
        if (r.get("market") != "PROP" or r.get("evidence_epoch") != EVIDENCE_EPOCH
                or r.get("model_family_id") != family):
            continue
        if (r.get("stat") not in STATS or r.get("market_source") != "the-odds-api"
                or r.get("sportsbook_key") not in BOOKS or not priced_evidence(r)
                or r.get("decision") not in {"BET", "PASS"}
                or not r.get("model_artifact_id")):
            exclusions["INVALID_EXACT_PRICE_OR_METADATA"] += 1
            continue
        raw, market = prob_number(r.get("raw_model_probability")), prob_number(r.get("market_probability"))
        pred, tip = timestamp(r.get("prediction_generated_at_utc")), timestamp(r.get("commence_time"))
        try:
            slate = date.fromisoformat(r.get("date"))
        except (TypeError, ValueError):
            slate = None
        if raw is None or market is None:
            exclusions["INVALID_PROBABILITY"] += 1
            continue
        if (pred is None or tip is None or pred >= tip or pred > as_of
                or slate is None or tip.astimezone(ET).date() != slate):
            exclusions["LATE_UNKNOWN_OR_FUTURE_ENTRY"] += 1
            continue
        pid = r.get("prediction_id")
        if not pid or pid in seen:
            raise ValueError("Missing or duplicate immutable prediction ID")
        seen.add(pid)
        grade = timestamp(r.get("graded_at_utc"))
        settled = r.get("outcome") in {"WIN", "LOSS"} and grade is not None and tip <= grade <= as_of
        if not settled:
            exclusions["NO_KNOWN_BINARY_OUTCOME_AS_OF"] += 1
        rows.append({**r, "market_probability": market, "raw_model_probability": raw,
                     "_pred": pred, "_grade": grade, "_settled": settled})
    return sorted(rows, key=lambda r: (r["date"], r["_pred"], r["prediction_id"])), dict(exclusions)


def training_rows(rows, day, cutoff):
    """An earlier slate alone is insufficient: its outcome must already be recorded."""
    return [r for r in rows if r["date"] < day and r["_settled"] and r["_grade"] < cutoff]


def fit(rows):
    dates = len({r["date"] for r in rows})
    eligible = len(rows) >= MIN_GRADED and dates >= MIN_CALIBRATION_DATES
    return {"rows": len(rows), "dates": dates, "eligible": eligible,
            "shrink": float(fit_prop_price_shrink(rows)) if eligible else None}


def blend(row, shrink):
    # Exact no-vig baseline; for positive nonzero blends mirror the V1 evaluation cap.
    market = row["market_probability"]
    if shrink == 0:
        return market
    return min(.75, max(.01, market + shrink*(row["raw_model_probability"]-market)))


def one_score(row, pooled, specific):
    p = {"market": row["market_probability"], "raw": row["raw_model_probability"],
         "pooled": blend(row, pooled), "per_stat": blend(row, specific)}
    y = int(row["outcome"] == "WIN")
    return {"date": row["date"], "stat": row["stat"], "research_bet": row["decision"] == "BET",
            "shrink": specific, "scores": {a: {"brier": (v-y)**2,
            "log_loss": -math.log(v if y else 1-v)} for a,v in p.items()}}


def score_fold(rows, train, days, cutoff):
    pooled = fit(train)
    by_stat = {s: fit([r for r in train if r["stat"] == s]) for s in STATS}
    scored, skipped = [], Counter()
    for row in rows:
        if not row["_settled"] or row["date"] not in days:
            continue
        specific = by_stat[row["stat"]]
        if not pooled["eligible"] or not specific["eligible"]:
            skipped[row["stat"]] += 1
            continue
        scored.append(one_score(row, pooled["shrink"], specific["shrink"]))
    info = {"test_dates": sorted(days), "fit_cutoff_utc": cutoff.isoformat(),
            "latest_training_grade_utc": max((r["_grade"] for r in train),default=None),
            "pooled": pooled, "per_stat": by_stat, "scored": len(scored),
            "skipped_insufficient_training": dict(skipped)}
    if info["latest_training_grade_utc"] is not None:
        info["latest_training_grade_utc"] = info["latest_training_grade_utc"].isoformat()
    return info, scored


def paired_date_interval(rows, metric, challenger="per_stat", reference="market"):
    by_day = defaultdict(list)
    for r in rows:
        by_day[r["date"]].append(r["scores"][challenger][metric]-r["scores"][reference][metric])
    if len(by_day) < MIN_HOLDOUT_DATES:
        return None
    blocks = [(sum(by_day[d]),len(by_day[d])) for d in sorted(by_day)]
    rng = random.Random(20261215)
    draws = []
    for _ in range(RESEARCH_DATE_DRAWS):
        sample = rng.choices(blocks,k=len(blocks))
        draws.append(sum(n for n,k in sample)/sum(k for n,k in sample))
    draws.sort()
    return [draws[int(.025*(len(draws)-1))], draws[int(.975*(len(draws)-1))]]


def summarize(rows):
    n = len(rows)
    dates = len({r["date"] for r in rows})
    if not n:
        return {"rows": 0, "dates": 0, "status": "INSUFFICIENT_EVIDENCE"}
    scores = {a:{m:fmean(r["scores"][a][m] for r in rows) for m in ("brier","log_loss")} for a in ARMS}
    deltas = {m:scores["per_stat"][m]-scores["market"][m] for m in ("brier","log_loss")}
    pooled_deltas = {m:scores["per_stat"][m]-scores["pooled"][m] for m in ("brier","log_loss")}
    if n<MIN_HOLDOUT_ROWS or dates<MIN_HOLDOUT_DATES:
        status = "INSUFFICIENT_EVIDENCE"
    elif all(abs(d)<1e-12 for d in deltas.values()):
        status = "TIED_MARKET_NO_EDGE"
    elif all(d<0 for d in deltas.values()):
        status = "EXPLORATORY_IMPROVEMENT"
    else:
        status = "NO_JOINT_IMPROVEMENT"
    return {"rows":n,"dates":dates,"status":status,"scores":scores,
            "candidate_minus_market":deltas,"candidate_minus_pooled":pooled_deltas,
            "candidate_minus_market_date_bootstrap_95":{m:paired_date_interval(rows,m) for m in deltas},
            "candidate_nonzero_weight_rows":sum(r["shrink"]>0 for r in rows)}


def summarize_fold_results(rows):
    return {"overall":summarize(rows),
            "per_stat":{s:summarize([r for r in rows if r["stat"]==s]) for s in STATS},
            "research_bets_only":summarize([r for r in rows if r["research_bet"]])}


def evaluate(rows):
    # Fixed date split replicates the existing 80/20 design, with stricter label timing.
    graded_dates = sorted({r["date"] for r in rows if r["_settled"]})
    if len(graded_dates)<MIN_CALIBRATION_DATES+1:
        return {"status":"INSUFFICIENT_DATED_EVIDENCE","available_graded_dates":len(graded_dates)}
    cut = max(1,int(len(graded_dates)*.8))
    day = graded_dates[cut]
    cutoff = min(r["_pred"] for r in rows if r["date"]==day)
    info,fixed_rows = score_fold(rows,training_rows(rows,day,cutoff),set(graded_dates[cut:]),cutoff)
    rolling, rolling_rows = [], []
    for day in graded_dates:
        cutoff = min(r["_pred"] for r in rows if r["date"]==day)
        train = training_rows(rows,day,cutoff)
        # No leaking a later outcome: both fit date and actual grading timestamp precede the first prediction.
        fold, scored = score_fold(rows,train,{day},cutoff)
        rolling.append(fold)
        rolling_rows.extend(scored)
    return {"status":"RESEARCH_REPLAY_COMPLETE","available_graded_dates":len(graded_dates),
            "fixed_holdout":{"fit":info,**summarize_fold_results(fixed_rows)},
            "walk_forward":{"folds":rolling,**summarize_fold_results(rolling_rows)}}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger",type=Path,default=Path("data/history/nba_forward_predictions.jsonl"))
    parser.add_argument("--calibration",type=Path,default=Path("models/edge_calibration.json"))
    parser.add_argument("--as-of",required=True,help="Timezone-aware information cutoff")
    # JSON to stdout only: no chance of overwriting the active calibration.
    args=parser.parse_args()
    calibration=json.loads(args.calibration.read_text())
    family=calibration["markets"]["prop_price"]["model_family_id"]
    if calibration.get("evidence_epoch") != EVIDENCE_EPOCH:
        raise ValueError("Active calibration epoch mismatch")
    as_of=timestamp(args.as_of)
    with args.ledger.open() as f:
        rows,excluded=read_rows(f,family,as_of)
    report={"policy":POLICY,"promotion_eligible":False,"model_override":False,
            "model_family_id":family,"evidence_epoch":EVIDENCE_EPOCH,
            "as_of_utc":as_of.isoformat(),"ledger_sha256":hashlib.sha256(args.ledger.read_bytes()).hexdigest(),
            "calibration_sha256":hashlib.sha256(args.calibration.read_bytes()).hexdigest(),
            "active_pooled_shrink":calibration["markets"]["prop_price"]["shrink"],
            "input_rows":len(rows),"graded_rows":sum(r["_settled"] for r in rows),
            "exclusions":excluded,"minimums":{"training_rows_per_market":MIN_GRADED,
            "training_dates":MIN_CALIBRATION_DATES,"holdout_rows":MIN_HOLDOUT_ROWS,
            "holdout_dates":MIN_HOLDOUT_DATES},
            "method":"Retrospective, exact first-observed priced BET/PASS; no future grading; fixed 80/20 and expanding walk-forward slate-date replay; shared V1 MLE estimator; scores on same rows; paired date-block intervals exploratory, five stat comparisons not multiplicity-adjusted; no live shadow publication.",
            **evaluate(rows)}
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
