"""Offline points/assists error attribution on immutable pre-tip V1 forecasts."""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from game_markets import priced_evidence  # noqa: E402
from minutes_calibration import actual_stat, box_index, game_key, norm, number, pretip, stamp, truth  # noqa: E402

STATS = ("PTS", "AST")
SEED = 20261215


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def load_day(root, day):
    raw = root / "data/raw"
    scores_path = raw / f"scores_{day}.csv"
    boxes_path = raw / f"result_player_box_{day}.csv"
    if not scores_path.is_file() or not boxes_path.is_file():
        return {}, {}
    finals = defaultdict(list)
    for r in read_csv(scores_path):
        if (r.get("game_date") == day and r.get("game_id") and
                (truth(r.get("is_final")) or r.get("status") == "STATUS_FINAL")):
            finals[str(r["game_id"])].append(r)
    # Duplicated final records cannot certify a join.
    scores = {k: v[0] for k, v in finals.items() if len(v) == 1}
    boxes = box_index(read_csv(boxes_path), day)
    return scores, boxes


def make_observation(r, scores, boxes):
    """Return a single eligible paired observation or its exclusion reason."""
    if r.get("outcome") not in ("WIN", "LOSS"):
        return None, "NOT_BINARY_GRADED"
    graded = stamp(r.get("graded_at_utc"))
    tip = stamp(r.get("commence_time"))
    if not pretip(r.get("prediction_generated_at_utc"), r.get("commence_time")) or not graded or graded <= tip:
        return None, "INVALID_TIMESTAMPS"
    if r.get("decision") not in ("BET", "PASS") or not priced_evidence(r):
        return None, "NOT_PRICED_BET_OR_PASS"
    box = boxes.get(game_key(r.get("game"), r.get("player")))
    if not box:
        return None, "MISSING_OR_AMBIGUOUS_BOX"
    score = scores.get(str(box.get("game_id")))
    if (not score or norm(r.get("game")) !=
            norm(str(score.get("away_team", "")) + " @ " + str(score.get("home_team", "")))):
        return None, "MISSING_OR_MISMATCHED_FINAL"
    pm, am = number(r.get("projected_minutes")), number(box.get("minutes"))
    pred, line, actual = number(r.get("projection")), number(r.get("line")), actual_stat(box, r["stat"])
    if truth(box.get("did_not_play")) or am is None or am <= 0:
        return None, "DNP_OR_INVALID_MINUTES"
    if pm is None or pm <= 0 or pm > 60 or am > 70 or any(v is None or v < 0 for v in (pred, line, actual)):
        return None, "INVALID_PROJECTION_OR_RESULT"
    if actual != number(r.get("actual")) or line == actual:
        return None, "STAT_OR_GRADE_MISMATCH"
    win = (actual > line) if r["side"] == "OVER" else (actual < line)
    if win != (r["outcome"] == "WIN"):
        return None, "STAT_OR_GRADE_MISMATCH"
    # This is an algebraic diagnostic, not a rerun of the nonlinear prop model.
    at_actual_minutes = pred * am / pm
    minutes_component = pred - at_actual_minutes
    residual_rate_component = at_actual_minutes - actual
    base = number(r.get("base_projected_minutes"))
    m2 = pred * (base + .25 * (pm - base)) / pm if base is not None and 0 < base <= 60 else None
    margin = number(score.get("actual_spread"))
    q3 = [number(score.get(f"{side}_q{i}")) for side in ("home", "away") for i in (1, 2, 3)]
    q3_margin = abs(sum(q3[:3]) - sum(q3[3:])) if None not in q3 else None
    probs = [number(r.get(k)) for k in ("raw_model_probability", "market_probability", "model_probability")]
    # Require all three on one common probability sample.
    if not all(p is not None and 0 <= p <= 1 for p in probs):
        probs = [None, None, None]
    delta = number(r.get("opportunity_minutes_delta"))
    team_side = box.get("home_away")
    opp = score.get("away_team" if team_side == "home" else "home_team") if team_side in ("home", "away") else None
    return {
        "date": r["date"], "stat": r["stat"], "pred": pred, "line": line, "actual": actual,
        "pm": pm, "am": am, "at_actual_minutes": at_actual_minutes,
        "minutes_component": minutes_component, "rate_component": residual_rate_component,
        "m2_scaled": m2, "raw_p": probs[0], "market_p": probs[1], "published_p": probs[2], "win": int(win),
        "boost": "UP" if delta is not None and delta > .5 else "CUT" if delta is not None and delta < -.5 else "UNCHANGED" if delta is not None else "UNKNOWN",
        "role": r.get("projected_role") or "UNKNOWN",
        "rotation_risk": r.get("rotation_risk_band") or "UNKNOWN",
        "vacancy": "RECORDED" if str(r.get("vacancy_sources") or "").strip() else "NOT_RECORDED",
        "q3_margin": "20_PLUS" if q3_margin is not None and q3_margin >= 20 else "UNDER_20" if q3_margin is not None else "UNKNOWN",
        "final_margin": "20_PLUS" if margin is not None and abs(margin) >= 20 else "UNDER_20" if margin is not None else "UNKNOWN",
        "minute_shortfall": "5_PLUS" if pm - am >= 5 else "OTHER",
        "opponent": opp or "UNKNOWN",
        "position": box.get("position") or "UNKNOWN",
    }, None


def collect(root, start, end, epoch, family):
    rows = defaultdict(list)
    with (root / "data/history/nba_forward_predictions.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            r = json.loads(line)
            if (r.get("evidence_epoch") == epoch and r.get("model_family_id") == family
                    and r.get("market") == "PROP" and r.get("stat") in STATS
                    and start <= str(r.get("date")) <= end):
                # Use a semantic key, not book/side or a mutable generated ranking key.
                key = (r["date"], *game_key(r.get("game"), r.get("player")), r["stat"])
                rows[key].append(r)
    counts = Counter()
    included = []
    days = {}
    for key, group in sorted(rows.items()):
        counts["candidate_rows"] += len(group)
        if len(group) != 1:
            counts["AMBIGUOUS_FORECAST"] += len(group)
            continue
        day = key[0]
        if day not in days:
            days[day] = load_day(root, day)
        obs, reason = make_observation(group[0], *days[day])
        if reason:
            counts[reason] += 1
        else:
            counts["included"] += 1
            included.append(obs)
    return included, dict(counts)


def paired_ci(rows, a, b, draws=2000):
    """Date-block paired MAE difference on the same rows (negative favors a)."""
    blocks = defaultdict(list)
    for r in rows:
        if r.get(a) is not None and r.get(b) is not None:
            blocks[r["date"]].append(abs(r[a] - r["actual"]) - abs(r[b] - r["actual"]))
    if not blocks:
        return None
    data = [(sum(v), len(v)) for _, v in sorted(blocks.items())]
    delta = sum(t for t, n in data) / sum(n for t, n in data)
    # Fewer than two clusters cannot estimate sampling uncertainty.
    interval = None
    if len(data) >= 2:
        rng = random.Random(SEED)
        vals = []
        for _ in range(draws):
            sample = rng.choices(data, k=len(data))
            vals.append(sum(t for t, n in sample) / sum(n for t, n in sample))
        vals.sort()
        interval = [vals[int((draws - 1) * p)] for p in (.025, .975)]
    return {"n": sum(n for t, n in data), "dates": len(data), "mae_delta": delta, "interval_95": interval}


def error_metrics(rows, field):
    errors = [r[field] - r["actual"] for r in rows if r.get(field) is not None]
    if not errors:
        return None
    return {"n": len(errors), "mae": mean(map(abs, errors)), "bias": mean(errors),
            "rmse": math.sqrt(mean(e * e for e in errors))}


def summarize(rows, intervals=False):
    if not rows:
        return {"n": 0}
    result = {
        "n": len(rows), "dates": len({r["date"] for r in rows}),
        "model": error_metrics(rows, "pred"), "market_line": error_metrics(rows, "line"),
        "actual_minutes_oracle": error_metrics(rows, "at_actual_minutes"),
        "minutes_mae": mean(abs(r["pm"] - r["am"]) for r in rows),
        "minutes_bias": mean(r["pm"] - r["am"] for r in rows),
        "minutes_component_bias": mean(r["minutes_component"] for r in rows),
        "rate_component_bias": mean(r["rate_component"] for r in rows),
        "minutes_component_mean_abs": mean(abs(r["minutes_component"]) for r in rows),
        "rate_component_mean_abs": mean(abs(r["rate_component"]) for r in rows),
        "overprojection_fraction": mean(r["pred"] > r["actual"] for r in rows),
    }
    eligible = [r for r in rows if r["m2_scaled"] is not None]
    result["m2_scaling_sensitivity"] = {
        "candidate": error_metrics(eligible, "m2_scaled"), "model_same_rows": error_metrics(eligible, "pred"),
        "market_same_rows": error_metrics(eligible, "line"),
    }
    prob = [r for r in rows if r["raw_p"] is not None]
    result["probability_same_rows"] = {"n": len(prob)}
    if prob:
        for p in ("raw_p", "market_p", "published_p"):
            result["probability_same_rows"][p] = {
                "mean_probability": mean(r[p] for r in prob),
                "brier": mean((r[p] - r["win"]) ** 2 for r in prob),
                "log_loss": mean(-math.log(max(.01, min(.99, r[p] if r["win"] else 1-r[p]))) for r in prob),
            }
        result["probability_same_rows"]["actual_win_fraction"] = mean(r["win"] for r in prob)
    if intervals:
        result["paired_date_bootstrap"] = {
            "model_minus_market": paired_ci(rows, "pred", "line"),
            "oracle_minus_model": paired_ci(rows, "at_actual_minutes", "pred"),
            "m2_minus_model": paired_ci(rows, "m2_scaled", "pred"),
        }
    return result


def audit(root, start, end, epoch, family):
    rows, coverage = collect(root, start, end, epoch, family)
    groups = {}
    for stat in STATS:
        sample = [r for r in rows if r["stat"] == stat]
        splits = {}
        for field in ("boost", "role", "rotation_risk", "vacancy", "q3_margin", "final_margin", "minute_shortfall", "opponent", "position"):
            by = defaultdict(list)
            for r in sample:
                by[r[field]].append(r)
            splits[field] = {k: summarize(v) for k, v in sorted(by.items())}
        groups[stat] = {"overall": summarize(sample, intervals=True), "splits": splits,
                        "actual_minutes_at_least_10_sensitivity": summarize([r for r in sample if r["am"] >= 10], intervals=True)}
    return {"policy": "OFFLINE_DISCOVERY_ONLY", "start": start, "end": end,
            "evidence_epoch": epoch, "model_family_id": family, "coverage": coverage, "stats": groups,
            "limitations": [
                "Same family, first-observed immutable priced forecasts; duplicate semantic keys excluded.",
                "Binary grades only; final box match required; no DNP or pending outcome imputation.",
                "Sportsbook line is a threshold and not necessarily the expected mean.",
                "Actual-minutes scaling is hindsight arithmetic, not a deployable or causal effect.",
                "Residual rate includes usage, accuracy, pace, opponent, randomness and model misspecification.",
                "M2 scaling holds forecast effective rate fixed; it is not a rerun or prospective validation of M2.",
                "Margin, actual minutes and box position are hindsight descriptions, not pregame features.",
                "Vacancy metadata identifies recorded adjustments, not confirmed inactive-player causality.",
                "Opponent and position splits are descriptive, multiple comparisons without adjustment.",
                "Probability scores are on the recorded side; log loss clipped to 1–99%.",
                "No attribution of injuries, blowouts, matchup or usage without archived feature-level evidence."
            ]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--epoch", required=True)
    p.add_argument("--family", required=True)
    a = p.parse_args()
    if date.fromisoformat(a.start) > date.fromisoformat(a.end):
        p.error("start must not follow end")
    print(json.dumps(audit(a.root, a.start, a.end, a.epoch, a.family), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
