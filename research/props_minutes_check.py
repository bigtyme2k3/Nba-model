"""Read-only diagnostic: do props on injury-boosted players lose more than the model predicted?

Uses graded pre-tip PROP rows in data/tracking/execution_daily, keeping the latest pre-tip
snapshot per date, game, player and stat. Groups by V1's opportunity_minutes_delta:
BOOSTED (> +0.5), CUT (< -0.5), UNCHANGED. Reports:
1. calibration of the published (calibrated) and raw model probabilities, and the market's;
2. stat projection bias, and what it would be at baseline minutes or with a 25% boost
   (projection scaled by minutes; ignores V1's usage multipliers);
3. how often boosted stats beat the line vs the model's P(over);
4. realised return of BET decisions.
Uncertainty: date-block bootstrap. Nothing is written unless --rows-out is given.

Usage (repository root):
    python research/props_minutes_check.py [--rows-out FILE]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from minutes_calibration import norm, pretip, stamp  # noqa: E402

SEED = 20261209


def load(root):
    rows = []
    for f in sorted((root / "data/tracking/execution_daily").glob("2026-*.json")):
        for r in json.loads(f.read_text(encoding="utf-8")).get("rows", []):
            if r.get("market") != "PROP" or r.get("outcome") not in ("WIN", "LOSS"):
                continue
            gen = r.get("execution_generated_at_utc") or r.get("prediction_generated_at_utc")
            if not pretip(gen, r.get("commence_time")):
                continue
            rows.append({"date": r["date"], "game": norm(r["game"]), "player": norm(r["player"]),
                         "stat": r["stat"], "side": r["side"], "line": r["line"], "odds": r.get("odds"),
                         "p": r.get("model_probability"), "p_raw": r.get("raw_model_probability"),
                         "p_mkt": r.get("market_probability"), "proj": r.get("projection"),
                         "actual": r.get("actual"), "win": r["outcome"] == "WIN", "decision": r.get("decision"),
                         "delta": r.get("opportunity_minutes_delta") or 0.0,
                         "pmin": r.get("projected_minutes"), "base_min": r.get("base_projected_minutes"),
                         "t": stamp(gen)})
    d = pd.DataFrame(rows).dropna(subset=["p", "proj", "actual", "pmin", "base_min"])
    d = d.sort_values("t").groupby(["date", "game", "player", "stat"]).tail(1).copy()
    d["grp"] = np.select([d.delta > 0.5, d.delta < -0.5], ["BOOSTED", "CUT"], "UNCHANGED")
    d["boost_band"] = pd.cut(d.delta, [-99, -0.5, 0.5, 2, 4, 99], labels=["cut", "none", "0.5-2", "2-4", "4+"])
    return d


def ci(df, fn, draws=2000, seed=SEED):
    by = {k: v for k, v in df.groupby("date")}
    keys = list(by)
    rng = np.random.default_rng(seed)
    return np.nanpercentile([fn(pd.concat([by[k] for k in rng.choice(keys, len(keys))]))
                             for _ in range(draws)], [2.5, 97.5])


def unit_return(r):
    if pd.isna(r.odds):
        return np.nan
    return (r.odds / 100 if r.odds > 0 else 100 / -r.odds) if r.win else -1.0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--rows-out", type=Path, help="optional CSV of the graded rows used")
    a = ap.parse_args()
    pd.set_option("display.width", 200)
    pd.set_option("display.float_format", "{:.3f}".format)
    d = load(a.root)
    print(f"graded pre-tip prop rows (latest per date/game/player/stat): {len(d)}, dates {d.date.nunique()}, "
          f"boosted share {(d.grp == 'BOOSTED').mean():.3f}, mean boost {d[d.grp == 'BOOSTED'].delta.mean():.2f} min")

    print("\n1. Calibration: realised win rate minus mean probability (published, raw, market)")
    for (g, side), x in d.dropna(subset=["p_raw", "p_mkt"]).groupby(["grp", "side"]):
        lo, hi = ci(x, lambda y: y.win.mean() - y.p_raw.mean())
        print(f"   {g:9s} {side:5s} n={len(x):4d} win {x.win.mean():.3f} | published {x.p.mean():.3f} "
              f"| raw {x.p_raw.mean():.3f} gap {x.win.mean() - x.p_raw.mean():+.3f} [{lo:+.3f}, {hi:+.3f}] "
              f"| market {x.p_mkt.mean():.3f}")
    over = d[d.side == "OVER"].dropna(subset=["p_raw"])
    extra = lambda y: ((y[y.grp == "BOOSTED"].win.mean() - y[y.grp == "BOOSTED"].p_raw.mean())
                       - (y[y.grp == "UNCHANGED"].win.mean() - y[y.grp == "UNCHANGED"].p_raw.mean()))
    lo, hi = ci(over, extra)
    print(f"   OVER raw overconfidence, boosted minus unchanged: {extra(over):+.3f} [{lo:+.3f}, {hi:+.3f}]")
    pub = d.dropna(subset=["p_mkt"])
    print(f"   published probability equals market on {np.isclose(pub.p, pub.p_mkt, atol=1e-6).mean():.3f} "
          f"of rows (see models/edge_calibration.json prop_price shrink)")

    print("\n2. Stat projection bias (projection - actual)")
    d["bias_v1"] = d.proj - d.actual
    d["bias_base_minutes"] = d.proj * d.base_min / d.pmin - d.actual
    d["bias_25pct"] = d.proj * (d.base_min + .25 * (d.pmin - d.base_min)) / d.pmin - d.actual
    print(d[d.grp != "CUT"].groupby(["grp", "stat"]).agg(
        n=("actual", "size"), actual=("actual", "mean"), bias_v1=("bias_v1", "mean"),
        bias_base_minutes=("bias_base_minutes", "mean"), bias_25pct=("bias_25pct", "mean")))
    b, u = d[d.grp == "BOOSTED"], d[d.grp == "UNCHANGED"]
    for col in ("bias_v1", "bias_base_minutes", "bias_25pct"):
        rel = lambda y, c=col: y[c].sum() / y.actual.sum()
        lo, hi = ci(b, rel)
        print(f"   boosted relative {col:17s} {rel(b):+.3f} [{lo:+.3f}, {hi:+.3f}]")
    print(f"   unchanged relative bias_v1          {u.bias_v1.sum() / u.actual.sum():+.3f}")

    print("\n3. Boosted rows: stat beat the line vs model P(over)")
    b = b.assign(p_over=np.where(b.side == "OVER", b.p, 1 - b.p), over_hit=b.actual > b.line)
    print(b.groupby("stat").agg(n=("over_hit", "size"), p_over_model=("p_over", "mean"),
                                over_hit=("over_hit", "mean")))

    print("\n4. BET decisions")
    bets = d[d.decision == "BET"].copy()
    bets["ret"] = bets.apply(unit_return, axis=1)
    print(f"   bets {len(bets)}, boosted share {(bets.grp == 'BOOSTED').mean():.3f} "
          f"(OVER bets {(bets[bets.side == 'OVER'].grp == 'BOOSTED').mean():.3f})")
    print(bets.groupby("grp").agg(n=("ret", "size"), win=("win", "mean"), market=("p_mkt", "mean"),
                                  raw=("p_raw", "mean"), ret_per_unit=("ret", "mean")))
    diff = lambda y: y[y.grp == "BOOSTED"].ret.mean() - y[y.grp != "BOOSTED"].ret.mean()
    lo, hi = ci(bets, diff)
    print(f"   return, boosted minus others: {diff(bets):+.3f} [{lo:+.3f}, {hi:+.3f}]")

    if a.rows_out:
        d.to_csv(a.rows_out, index=False)
        print(f"\nrows → {a.rows_out}")


if __name__ == "__main__":
    main()
