"""Read-only minutes V2 study. No training, publication, or live model changes."""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
from datetime import date, timedelta
from pathlib import Path

from minutes_calibration import adjusted_rows, box_index, grade, read_json

WEIGHTS = (0.0, 0.25, 1.0)
DISCOVERY_WEIGHTS = (0.0, 0.25, 0.5, 0.75, 1.0)
FROZEN_WEIGHT = 0.25
PROSPECTIVE_FROM = date(2026, 12, 9)
CONTROLS = (0.0, 1.0)
BOOTSTRAP_DRAWS = 2000
BOOTSTRAP_SEED = 20261209


def eligible(rows):
    return [r for r in rows if r["status"] == "MATCHED"
            and all(isinstance(r.get(k), (int, float))
                    and math.isfinite(r[k]) for k in ("base", "projected", "actual"))
            and r["actual"] > 0 and 0 <= r["base"] <= 48
            and 0 <= r["projected"] <= 48]


def projection(row, weight):
    return row["base"] + weight * (row["projected"] - row["base"])


def metrics(rows, weight):
    errors = [projection(r, weight) - r["actual"] for r in rows]
    n = len(errors)
    return {"n": n, "mae": sum(map(abs, errors)) / n if n else None,
            "bias": sum(errors) / n if n else None,
            "rmse": math.sqrt(sum(e * e for e in errors) / n) if n else None,
            "within_5": sum(abs(e) <= 5 for e in errors) / n if n else None}


def compare(rows, weights=WEIGHTS):
    return {str(w): metrics(rows, w) for w in weights}


def date_block_bootstrap(rows, candidate, control, draws=BOOTSTRAP_DRAWS, seed=BOOTSTRAP_SEED):
    """Paired MAE difference (candidate - control), resampling whole slate dates.

    Negative favours the candidate. Dates are resampled with replacement, keeping
    every player-game of a drawn date together, so same-slate dependence is kept.
    """
    blocks = {}
    for r in rows:
        diff = abs(projection(r, candidate) - r["actual"]) - abs(projection(r, control) - r["actual"])
        total, n = blocks.get(r["date"], (0.0, 0))
        blocks[r["date"]] = (total + diff, n + 1)
    dates = sorted(blocks)
    result = {"candidate": candidate, "control": control, "dates": len(dates), "n": len(rows),
              "draws": draws, "seed": seed}
    if len(dates) < 2:
        return {**result, "status": "INSUFFICIENT_DATES"}
    observed = sum(t for t, _ in blocks.values()) / len(rows)
    rng = random.Random(seed)
    stats = []
    for _ in range(draws):
        picks = [blocks[rng.choice(dates)] for _ in dates]
        stats.append(sum(t for t, _ in picks) / sum(n for _, n in picks))
    stats.sort()
    return {**result, "status": "OK", "mae_diff": observed,
            "ci95": [stats[int(.025 * draws)], stats[int(.975 * draws) - 1]],
            "share_candidate_better": sum(s < 0 for s in stats) / draws}


def uncertainty(rows, candidate=FROZEN_WEIGHT, controls=CONTROLS):
    return {str(c): date_block_bootstrap(rows, candidate, c) for c in controls}


def groups(rows):
    return {"overall": rows,
            "opportunity_up": [r for r in rows if r["projected"] > r["base"] + .01],
            "projected_starter": [r for r in rows if r.get("role") == "STARTER"],
            "projected_bench": [r for r in rows if r.get("role") == "BENCH"]}


def summarize(rows, weights=WEIGHTS):
    return {name: compare(g, weights) for name, g in groups(rows).items()}


def collect(start, end, root):
    all_rows, coverage = [], []
    for i in range((end - start).days + 1):
        d = (start + timedelta(days=i)).isoformat()
        box = root / "data/raw" / ("result_player_box_" + d + ".csv")
        execution = root / "data/tracking/execution_daily" / (d + ".json")
        if not box.exists() or not execution.exists():
            coverage.append({"date": d, "status": "MISSING_INPUT", "n": 0})
            continue
        with box.open(newline="", encoding="utf-8") as f:
            actuals = box_index(csv.DictReader(f), d)
        rows = grade(adjusted_rows(read_json(execution).get("rows", []), d), actuals, d)
        selected = eligible(rows)
        coverage.append({"date": d, "status": "GRADED" if selected else "NO_ELIGIBLE_ROWS",
                         "n": len(selected), "excluded": len(rows) - len(selected),
                         "metrics": compare(selected)})
        all_rows.extend(selected)
    return all_rows, coverage


def run(start, end, root=Path(".")):
    if end < start or (end - start).days > 119:
        raise ValueError("Require an ordered range of at most 120 calendar days")
    if start < PROSPECTIVE_FROM <= end:
        raise ValueError("Do not mix retrospective and prospective dates")
    rows, coverage = collect(start, end, root)
    discovery = start == date(2026, 11, 24) and end == date(2026, 11, 27)
    weights = DISCOVERY_WEIGHTS if discovery else WEIGHTS
    return {"policy": "READ_ONLY_RESEARCH_NO_LIVE_CHANGES",
            "period": "PROSPECTIVE" if start >= PROSPECTIVE_FROM else "RETROSPECTIVE",
            "start": start.isoformat(), "end": end.isoformat(),
            "frozen_weight": FROZEN_WEIGHT,
            "coverage": coverage, "summary": summarize(rows, weights),
            "date_bootstrap": {name: uncertainty(g) for name, g in groups(rows).items()},
            "limitations": ["Retained pre-tip execution sample, not the full team rotation.",
                            "Historical results are exploratory; dates and player games are dependent.",
                            "No probability, pricing, availability or live model changes.",
                            "Actual minutes are used only to grade fixed archived forecasts."]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", required=True, type=date.fromisoformat)
    p.add_argument("--end", required=True, type=date.fromisoformat)
    p.add_argument("--root", type=Path, default=Path("."))
    a = p.parse_args()
    print(json.dumps(run(a.start, a.end, a.root), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
