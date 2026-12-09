"""Read-only diagnostic: why V1 injury redistribution over-projects minutes.

1. Double-counting. For each graded, boosted prop player-game, count how many of the
   recipient's last 5 and 10 games (the windows behind base = .65*avg5 + .35*avg10) each
   injured donor (`vacancy_sources`) had already missed:
   stale share = .65*missed5/n5 + .35*missed10/n10 (0 = brand-new absence, 1 = fully baked in).
2. Team budget. For complete regulation team-games, sum the prior-only baselines of the
   players who played and compare with 240, by minutes left by absent recent regulars.
   This uses hindsight about who played: it describes room, it is not a forecast.

Usage (repository root):
    python research/minutes_double_count.py --start 2026-10-27 --end 2026-12-07 [--rows-out FILE]
"""
from __future__ import annotations

import argparse
import csv
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from minutes_calibration import adjusted_rows, box_index, game_key, grade, norm, read_json  # noqa: E402
from minutes_v2_study import eligible  # noqa: E402


def load_played(root):
    logs = pd.read_csv(root / "data/processed/player_logs.csv", low_memory=False,
                       usecols=["game_id", "game_date", "team", "player", "actual_minutes"])
    logs = logs[logs.game_date >= "2026-10-01"].copy()
    logs["key"] = logs.player.map(norm)
    logs["m"] = pd.to_numeric(logs.actual_minutes, errors="coerce")
    # `minutes` in player_logs is the prior 5-game rolling mean; actual minutes are `actual_minutes`.
    return logs[logs.m.fillna(0) > 0].sort_values("game_date")


def sources_for(raw, target):
    """vacancy_sources by (game, player) and snapshot time, from the archived pre-tip rows."""
    out = {}
    for r in raw:
        if r.get("date") == target and r.get("market") == "PROP":
            gen = r.get("execution_generated_at_utc") or r.get("prediction_generated_at_utc")
            out.setdefault(game_key(r.get("game"), r.get("player")), {})[gen] = r.get("vacancy_sources") or ""
    return out


def double_count(root, start, end, played):
    games = {k: g[["game_id", "game_date"]].values.tolist() for k, g in played.groupby("key")}
    appeared = set(zip(played.game_id, played.key))
    records, unmatched = [], 0
    d = start
    while d <= end:
        ds = d.isoformat(); d += timedelta(days=1)
        box = root / f"data/raw/result_player_box_{ds}.csv"
        ex = root / f"data/tracking/execution_daily/{ds}.json"
        if not box.exists() or not ex.exists():
            continue
        raw = read_json(ex).get("rows", [])
        with box.open(newline="", encoding="utf-8") as f:
            actuals = box_index(csv.DictReader(f), ds)
        srcmap = sources_for(raw, ds)
        for r in eligible(grade(adjusted_rows(raw, ds), actuals, ds)):
            if r["projected"] <= r["base"] + .01:
                continue
            gens = srcmap.get(game_key(r["game"], r["player"]), {})
            src = next((v for g, v in gens.items() if g and g.replace("Z", "+00:00")[:19] == r["generated"][:19]),
                       None)
            if src is None and len(set(gens.values())) == 1:
                src = next(iter(gens.values()))
            donors = [norm(x) for x in (src or "").split("|") if x.strip()]
            hist = [g for g in games.get(norm(r["player"]), []) if g[1] < ds]
            last10, last5 = hist[-10:], hist[-5:]
            shares = []
            for dk in donors:
                if dk not in games:
                    unmatched += 1
                    continue
                if last5 and last10:
                    m5 = sum((g[0], dk) not in appeared for g in last5)
                    m10 = sum((g[0], dk) not in appeared for g in last10)
                    shares.append(.65 * m5 / len(last5) + .35 * m10 / len(last10))
            records.append({"date": ds, "player": r["player"], "role": r.get("role"), "base": r["base"],
                            "v1": r["projected"], "actual": r["actual"], "delta": r["projected"] - r["base"],
                            "donors": len(donors), "stale": sum(shares) / len(shares) if shares else None})
    return pd.DataFrame(records), unmatched


def realised_slope(g):
    """Share of the boost that showed up: least-squares slope of (actual - base) on boost."""
    return float((g.delta * (g.actual - g.base)).sum() / (g.delta ** 2).sum())


def date_ci(df, fn, draws=2000, seed=20261208):
    by = {k: v for k, v in df.groupby("date")}
    keys = list(by)
    rng = np.random.default_rng(seed)
    stats = [fn(pd.concat([by[k] for k in rng.choice(keys, len(keys))])) for _ in range(draws)]
    return np.percentile(stats, [2.5, 97.5])


def budget(played, start):
    p = played.copy()
    g = p.groupby("player").m
    p["base"] = (.65 * g.transform(lambda s: s.shift().rolling(5, min_periods=3).mean())
                 + .35 * g.transform(lambda s: s.shift().rolling(10, min_periods=3).mean())).clip(0, 42)
    tg = p.groupby(["game_id", "team", "game_date"]).agg(
        actual=("m", "sum"), base=("base", "sum"), missing=("base", lambda s: s.isna().sum())).reset_index()
    tg = tg[(tg.game_date >= start.isoformat()) & tg.actual.between(238, 242) & (tg.missing == 0)].copy()
    known = p.dropna(subset=["base"])

    def vacated(r):
        lo = str((pd.Timestamp(r.game_date) - pd.Timedelta(days=10)).date())
        prior = known[(known.team == r.team) & (known.game_date < r.game_date) & (known.game_date >= lo)]
        last = prior.groupby("player").tail(1)
        here = set(p[(p.game_id == r.game_id) & (p.team == r.team)].player)
        return last[(~last.player.isin(here)) & (last.base >= 6)].base.sum()

    tg["vacated"] = tg.apply(vacated, axis=1)
    tg["room"] = 240 - tg.base
    tg["band"] = pd.cut(tg.vacated, [-1, .01, 15, 30, 50, 300], labels=["none", "<15", "15-30", "30-50", "50+"])
    return tg


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", required=True, type=date.fromisoformat)
    ap.add_argument("--end", required=True, type=date.fromisoformat)
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--rows-out", type=Path, help="optional CSV of per-player-game rows")
    a = ap.parse_args()
    pd.set_option("display.width", 200)
    pd.set_option("display.float_format", "{:.3f}".format)
    played = load_played(a.root)

    df, unmatched = double_count(a.root, a.start, a.end, played)
    k = df.dropna(subset=["stale"]).copy()
    print(f"1. Double-counting: boosted graded rows {len(df)}, dates {df.date.nunique()}, "
          f"no stale share {df.stale.isna().sum()}, unmatched donor names {unmatched}")
    print(f"   share with a donor already missing some recent games: {(k.stale > 0).mean():.3f}; "
          f"median stale share {k.stale.median():.3f}")
    k["band"] = pd.cut(k.stale, [-.001, 0.0, .5, 1.0], labels=["NEW (0)", "PARTIAL (0-.5]", "STALE (>.5)"])
    k["eb"], k["ev"] = k.base - k.actual, k.v1 - k.actual
    print(k.groupby("band", observed=True).agg(n=("ev", "size"), boost=("delta", "mean"),
                                                base_bias=("eb", "mean"), v1_bias=("ev", "mean"),
                                                realised=("delta", lambda s: realised_slope(k.loc[s.index]))))
    fresh, stale = k[k.stale <= .25], k[k.stale > .25]
    diff = lambda x: realised_slope(x[x.stale <= .25]) - realised_slope(x[x.stale > .25])
    print(f"   realised share: all {realised_slope(k):.2f} {date_ci(k, realised_slope).round(2)}, "
          f"fresh (<=.25) {realised_slope(fresh):.2f}, staler {realised_slope(stale):.2f}, "
          f"difference {diff(k):.2f} {date_ci(k, diff).round(2)}")
    k["fresh_only"] = k.base + k.delta * (1 - k.stale)
    for name, pred in (("baseline", k.base), ("V1", k.v1), ("new-absence-only", k.fresh_only),
                       ("25% shrink", k.base + .25 * k.delta)):
        e = pred - k.actual
        print(f"   {name:18s} MAE {e.abs().mean():.3f}  bias {e.mean():+.3f}")

    tg = budget(played, a.start)
    print(f"\n2. Team budget: complete regulation team-games {len(tg)}, dates {tg.game_date.nunique()}")
    print(tg.groupby("band", observed=True).agg(n=("room", "size"), vacated=("vacated", "mean"),
                                                baselines_of_players_who_played=("base", "mean"),
                                                room_left=("room", "mean")))
    s = tg[tg.vacated > 0]
    print(f"   room / vacated minutes overall: {s.room.sum() / s.vacated.sum():.3f}")

    if a.rows_out:
        df.to_csv(a.rows_out, index=False)
        print(f"\nrows → {a.rows_out}")


if __name__ == "__main__":
    main()
