"""Frozen, read-only assist rate challenger; archived evidence only."""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
import sys

# Support direct execution from a repository checkout.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from minutes_calibration import (adjusted_rows, box_index, game_key, grade, number,
                                 read_json, truth, pretip, stamp)
from minutes_v2_study import eligible, projection

PROSPECTIVE_FROM = date(2026, 12, 20)
HISTORY_GAMES = 10
MIN_GAMES = 5
MIN_MINUTES = 100
MIN_DATES = 14
MIN_ROWS = 500
MIN_RELATIVE_MAE_GAIN = .01
BOOTSTRAP_DRAWS = 2000
SEED = 20261219
ARMS = ("v1", "m2_v1_rate", "baseline_prior_rate", "m2_prior_rate")
CONTROLS = ARMS[:-1]
CANDIDATE = ARMS[-1]


def played(row):
    m = number(row.get("minutes"))
    return m is not None and m > 0 and not truth(row.get("did_not_play"))


def index_history(rows):
    """Fail closed on ambiguous player/game identities or invalid historical dates."""
    history = defaultdict(list)
    seen = set()
    for r in rows:
        day = date.fromisoformat(r["game_date"])
        key = (str(r.get("player_id") or "").strip(), str(r.get("game_id") or "").strip())
        if not all(key) or key in seen:
            raise ValueError("Missing or duplicate historical player/game identity")
        seen.add(key)
        if played(r):
            history[key[0]].append((day, r))
    return history


def prior_rate(history, target, team):
    """Pooled assists/minute; same team, strictly earlier Eastern slate dates."""
    if not team:
        return None
    past = sorted(
        ((d, r) for d, r in history if d < target and r.get("team_abbr") == team),
        key=lambda item: (item[0], str(item[1]["game_id"]))
    )[-HISTORY_GAMES:]
    if len(past) < MIN_GAMES:
        return None
    minutes = [number(r.get("minutes")) for _, r in past]
    assists = [number(r.get("ast")) for _, r in past]
    if any(v is None or v <= 0 for v in minutes) or any(v is None or v < 0 for v in assists):
        return None
    if sum(minutes) < MIN_MINUTES:
        return None
    return sum(assists) / sum(minutes)


def evaluate_day(day, box_rows, execution_rows, history):
    """Use one latest pre-tip player snapshot; use same-game box ONLY to grade/link."""
    target = day.isoformat()
    boxes = box_index(box_rows, target)
    archived = adjusted_rows(execution_rows, target)
    # Reject conflicting baseline minutes at the newest valid player snapshot.
    # adjusted_rows already rejects conflicting projected minutes and stat projections.
    newest = defaultdict(list)
    for row in execution_rows:
        t = row.get("execution_generated_at_utc") or row.get("prediction_generated_at_utc")
        if (row.get("date") == target and row.get("market") == "PROP"
                and number(row.get("projected_minutes")) is not None and pretip(t, row.get("commence_time"))):
            newest[game_key(row.get("game"), row.get("player"))].append((stamp(t), row))
    conflicts = set()
    for key, candidates in newest.items():
        latest = max(t for t, _ in candidates)
        bases = {number(r.get("base_projected_minutes")) for t, r in candidates if t == latest}
        if len(bases) != 1 or None in bases:
            conflicts.add(key)
    for key in conflicts:
        archived.pop(key, None)
    matched = grade(archived, boxes, target)
    valid = eligible(matched)
    excluded = Counter({"invalid_minutes_or_actual": len(matched) - len(valid),
                        "conflicting_or_missing_baseline": len(conflicts)})
    rows = []
    for r in valid:
        # Actuals and same-day player IDs join the already-observed game/player
        # identity. No same-day stats, actual minutes or availability enter forecasts.
        key = game_key(r["game"], r["player"])
        box = boxes.get(key)
        if not box or not box.get("player_id") or not box.get("team_abbr"):
            excluded["missing_identity"] += 1
            continue
        if r["projected"] <= 0:
            excluded["nonpositive_v1_minutes"] += 1
            continue
        a = next((s for s in r["stat_diagnostic"] if s["stat"] == "AST"), None)
        if a is None or a["projection"] < 0 or a["actual"] < 0:
            excluded["missing_or_invalid_ast"] += 1
            continue
        rate = prior_rate(history.get(str(box["player_id"]), []), day, box["team_abbr"])
        if rate is None:
            excluded["insufficient_prior_rate"] += 1
            continue
        m2 = projection(r, .25)
        rows.append({
            "date": target, "role": r.get("role"), "opportunity_up": r["projected"] > r["base"] + .01,
            "actual": a["actual"], "v1": a["projection"],
            "m2_v1_rate": m2 * a["projection"] / r["projected"],
            "baseline_prior_rate": r["base"] * rate,
            CANDIDATE: m2 * rate,
        })
    return rows, {"date": target, "status": "GRADED" if rows else "NO_ELIGIBLE_ROWS",
                  "player_snapshots": len(archived), "n": len(rows), "excluded": dict(excluded)}


def metrics(rows, arm):
    errors = [r[arm] - r["actual"] for r in rows]
    if not errors:
        return {"n": 0, "mae": None, "bias": None, "rmse": None}
    n = len(errors)
    return {"n": n, "mae": sum(map(abs, errors)) / n, "bias": sum(errors) / n,
            "rmse": math.sqrt(sum(e*e for e in errors) / n)}


def bootstrap(rows, control):
    """Paired candidate-minus-control MAE; resample complete slate dates."""
    blocks = defaultdict(lambda: [0., 0])
    for r in rows:
        block = blocks[r["date"]]
        block[0] += abs(r[CANDIDATE] - r["actual"]) - abs(r[control] - r["actual"])
        block[1] += 1
    groups = [blocks[d] for d in sorted(blocks)]
    result = {"dates": len(groups), "n": len(rows), "draws": BOOTSTRAP_DRAWS, "seed": SEED}
    if len(groups) < 2:
        return {**result, "status": "INSUFFICIENT_DATES", "mae_diff": None, "ci95": None}
    rng = random.Random(SEED)
    draws = []
    for _ in range(BOOTSTRAP_DRAWS):
        sampled = [rng.choice(groups) for _ in groups]
        draws.append(sum(s for s, _ in sampled) / sum(n for _, n in sampled))
    draws.sort()
    return {**result, "status": "OK", "mae_diff": sum(s for s, _ in groups) / len(rows),
            "ci95": [draws[50], draws[1949]]}


def summarize(rows):
    scopes = {"overall": rows, "opportunity_up": [r for r in rows if r["opportunity_up"]],
              "projected_starters": [r for r in rows if r["role"] == "STARTER"],
              "projected_bench": [r for r in rows if r["role"] == "BENCH"]}
    return {scope: {"metrics": {a: metrics(sub, a) for a in ARMS},
                    "uncertainty": {a: bootstrap(sub, a) for a in CONTROLS}}
            for scope, sub in scopes.items()}


def review_gate(rows, overall, prospective):
    dates = len({r["date"] for r in rows})
    m = overall["metrics"]
    candidate = m[CANDIDATE]
    gain = {}
    for a in CONTROLS:
        control = m[a]["mae"]
        gain[a] = (control - candidate["mae"]) / control if control and candidate["mae"] is not None else None
    checks = {
        "prospective_only": prospective,
        "min_dates": dates >= MIN_DATES,
        "min_rows": len(rows) >= MIN_ROWS,
        "material_mae_gain_vs_every_control": all(v is not None and v >= MIN_RELATIVE_MAE_GAIN for v in gain.values()),
        "date_block_ci_excludes_zero_vs_every_control": all(
            overall["uncertainty"][a]["ci95"] is not None and overall["uncertainty"][a]["ci95"][1] < 0
            for a in CONTROLS),
        "rmse_not_worse_vs_every_control": candidate["rmse"] is not None and all(
            candidate["rmse"] <= m[a]["rmse"] for a in CONTROLS),
    }
    return {"status": "ELIGIBLE_FOR_MANUAL_REVIEW" if all(checks.values()) else "HOLD",
            "checks": checks, "relative_mae_gain": gain, "dates": dates, "n": len(rows),
            "min_dates": MIN_DATES, "min_rows": MIN_ROWS, "min_relative_mae_gain": MIN_RELATIVE_MAE_GAIN,
            "promotion_authorized": False}


def run(start, end, root=Path("."), history_path=None, discovery=False):
    if end < start or (end - start).days > 119:
        raise ValueError("Require an ordered range of at most 120 calendar days")
    if discovery:
        if end >= PROSPECTIVE_FROM:
            raise ValueError("Discovery must end before the prospective cutoff")
    elif start < PROSPECTIVE_FROM:
        raise ValueError("Prospective start must be on or after 2026-12-20")
    path = history_path or root / "data/raw/espn_current_player_box_2026.csv"
    if not path.is_file():
        raise FileNotFoundError(path)
    with path.open(newline="", encoding="utf-8") as f:
        history = index_history(csv.DictReader(f))
    history_max = max((day for games in history.values() for day, _ in games), default=None)
    rows, coverage = [], []
    for i in range((end-start).days+1):
        day = start + timedelta(days=i)
        d = day.isoformat()
        box = root / "data/raw" / f"result_player_box_{d}.csv"
        execution = root / "data/tracking/execution_daily" / f"{d}.json"
        if not box.is_file() or not execution.is_file():
            coverage.append({"date": d, "status": "MISSING_INPUT", "n": 0,
                             "missing": [p.name for p in (box, execution) if not p.is_file()]})
            continue
        if history_max is None or history_max < day:
            coverage.append({"date": d, "status": "HISTORY_NOT_CURRENT", "n": 0})
            continue
        with box.open(newline="", encoding="utf-8") as f:
            sub, entry = evaluate_day(day, list(csv.DictReader(f)), read_json(execution).get("rows", []), history)
        rows.extend(sub)
        coverage.append(entry)
    summary = summarize(rows)
    return {"policy": "READ_ONLY_ASSIST_RATE_RESEARCH_NO_MODEL_CHANGES",
            "period": "DISCOVERY" if discovery else "PROSPECTIVE",
            "start": start.isoformat(), "end": end.isoformat(), "prospective_from": PROSPECTIVE_FROM.isoformat(),
            "frozen_rule": {"history_games": HISTORY_GAMES, "min_games": MIN_GAMES, "min_minutes": MIN_MINUTES,
                            "minutes_adjustment_weight": .25, "same_team_only": True},
            "history_file": str(path), "history_max_played_date": history_max.isoformat() if history_max else None, "coverage": coverage, "summary": summary,
            "review_gate": review_gate(rows, summary["overall"], not discovery),
            "limitations": ["Conditional on players who played and have retained priced pre-tip projections.",
                            "Same-game result box identity is used only for record linkage/grading.",
                            "Prior date filtering is not a claim that later archive corrections were known pre-tip.",
                            "Deterministic chronological archive replay, not a separately recorded live forecast.",
                            "No probability calibration, prices, production forecasts, or promotion are modified."]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--history", type=Path)
    parser.add_argument("--discovery", action="store_true", help="explicitly evaluate only pre-cutoff dates")
    a = parser.parse_args()
    print(json.dumps(run(a.start, a.end, a.root, a.history, a.discovery), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
