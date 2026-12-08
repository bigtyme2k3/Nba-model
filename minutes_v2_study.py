"""Read-only minutes V2 study. No training, publication, or live model changes."""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import date, timedelta
from pathlib import Path

from minutes_calibration import adjusted_rows, box_index, grade, read_json

WEIGHTS = (0.0, 0.25, 1.0)
DISCOVERY_WEIGHTS = (0.0, 0.25, 0.5, 0.75, 1.0)
FROZEN_WEIGHT = 0.25
PROSPECTIVE_FROM = date(2026, 12, 9)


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


def summarize(rows, weights=WEIGHTS):
    return {"overall": compare(rows, weights),
            "opportunity_up": compare([r for r in rows if r["projected"] > r["base"] + .01], weights),
            "projected_starter": compare([r for r in rows if r.get("role") == "STARTER"], weights),
            "projected_bench": compare([r for r in rows if r.get("role") == "BENCH"], weights)}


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
