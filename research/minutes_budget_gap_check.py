"""Read-only diagnostic: is a team's predicted 240-minute gap real? (Behind M5c's 30% damping.)

For each team-game with an archived injury snapshot, compute M5c's rotation pool, the expected
team minutes (sum of availability x baseline) and the gap (240 - expected). Then compare it
with the real slack: regulation team minutes minus the baselines of the pool players who
actually played. A slope near 1 means the gap is real; near 0 means it is mostly phantom.

Hindsight only: it uses the day's latest snapshot and actual box scores, so it describes the
retrospective period and is never a forecast input. Prints to stdout; writes nothing.

    python research/minutes_budget_gap_check.py --start 2026-10-27 --end 2026-12-07 [--step 1]
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import minutes_structural_study as m  # noqa: E402


def positive_int(text):
    """argparse type: a whole number of days, at least 1."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"--step must be a whole number of days, got {text!r}")
    if value < 1:
        raise argparse.ArgumentTypeError(f"--step must be at least 1, got {value}")
    return value


def team_rows(root, day, logs):
    ds = day.isoformat()
    snaps = m.list_snapshots(root, ds)
    box_path = root / "data/raw" / f"result_player_box_{ds}.csv"
    if not snaps or not box_path.exists():
        return []
    box = pd.read_csv(box_path)
    box["key"] = box["player_name"].map(m.norm)
    box["minutes"] = pd.to_numeric(box["minutes"], errors="coerce").fillna(0)
    profiles = m.prior_profiles(logs, ds)
    history = m.TeamHistory(logs, ds)
    out = m.out_keys(m.load_snapshot(snaps[-1][1]))
    rows = []
    for abbr, name, loc in box[["team_abbr", "team_name", "team_location"]].drop_duplicates().itertuples(index=False):
        team = f"{loc} {name}"
        deltas, info = m.m5c_deltas(profiles, out, history, team)
        if not info["pool"]:
            continue
        tb = box[box["team_abbr"] == abbr]
        played = set(tb.loc[tb["minutes"] > 0, "key"])
        base = dict(zip(profiles["key"], pd.to_numeric(profiles["projected_minutes"], errors="coerce")))
        rows.append({"date": ds, "team": team, "pool": info["pool"], "played": len(played),
                     "expected": info["expected"], "gap": info["gap"],
                     "real_slack": min(tb["minutes"].sum(), m.TEAM_BUDGET)
                     - sum(base[k] for k in deltas if k in played)})
    return rows


def summarise(df):
    print(f"team-games {len(df)}; mean pool {df['pool'].mean():.1f}, played {df['played'].mean():.1f}, "
          f"expected {df['expected'].mean():.1f}; share over budget {(df['gap'] < 0).mean():.2f}")
    for label, g in (("gap > 0", df[df["gap"] > 0]), ("gap < 0", df[df["gap"] < 0])):
        if len(g) < 2:
            continue
        x, y = g["gap"], g["real_slack"]
        print(f"{label}: n={len(g)} mean gap {x.mean():+.1f} mean real slack {y.mean():+.1f} "
              f"slope {(x * y).sum() / (x * x).sum():.2f} corr {x.corr(y):.2f}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", required=True, type=date.fromisoformat)
    p.add_argument("--end", required=True, type=date.fromisoformat)
    p.add_argument("--step", type=positive_int, default=1, help="days between sampled dates (>= 1)")
    p.add_argument("--root", type=Path, default=Path("."))
    a = p.parse_args(argv)
    if a.end < a.start:
        p.error("--end must not be before --start")
    logs = m.load_logs(a.root)
    rows = []
    d = a.start
    while d <= a.end:
        rows += team_rows(a.root, d, logs)
        d += timedelta(days=a.step)
    if rows:
        summarise(pd.DataFrame(rows))
    else:
        print("no team-games with a snapshot and box score")


if __name__ == "__main__":
    main()
