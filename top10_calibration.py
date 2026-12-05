"""
top10_calibration.py
--------------------
Calibration check on the model's strongest opinions only (user request 2026-11-23).

The main prop calibration (calibrate_edges.py) uses every graded prop. This asks the
narrower question behind the data-collection picks: on each day's 10 largest
raw-model-minus-market gaps (one per player, FanDuel/DraftKings/Fanatics, current
props model family), does the model's probability beat the market's?

Selection is made from every priced row the model published before the games, whatever
happened after (pending, void and pushed rows keep their rank and are counted, then left
out of scoring), so outcomes never decide which rows are in the top 10.

  record       wins, win rate, mean raw model probability, mean no-vig market
               probability, flat 1u follow units at the recorded price; fade units at
               the recorded opposite price, with prices reconstructed from the no-vig
               pair reported separately; 95% intervals by resampling whole dates
  live         the DATA_COLLECTION BET rows actually issued (availability and portfolio
               guards applied), kept apart from the retrospective rule above, which
               does not reproduce those guards
  buckets      the same by gap size (how overconfident the model is as the gap grows)
  temporal     fit the shrink s in  P = market + s * (raw - market)  on earlier dates,
               score later dates (Brier, log loss) against the market alone (s = 0) and
               the raw model (s = 1); same date split rule as calibrate_edges.py

Research only. Nothing here changes models/edge_calibration.json, a probability, a
pick or a BET decision.

Usage:
    python top10_calibration.py
Output:
    data/tracking/top10_calibration.json
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import random

from calibrate_edges import LEDGER, MIN_CALIBRATION_DATES, SHRINK_GRID, _num
from data_bets_report import opposite_from_pair
from forward_ledger import EVIDENCE_EPOCH
from game_markets import priced_evidence
from model_publication import model_family_id

OUT = Path("data/tracking/top10_calibration.json")
BOOKS = {"fanduel", "draftkings", "fanatics"}
PER_DAY = 10
MIN_TRAIN, MIN_HOLDOUT = 40, 20
BUCKETS = [(0.0, 0.05), (0.05, 0.10), (0.10, 0.15), (0.15, 1.0)]
SETTLED = {"WIN", "LOSS"}
MIN_EVIDENCE_DATES, MIN_EVIDENCE_ROWS = 20, 200   # below either, results are labelled exploratory
BOOTSTRAP_DRAWS, BOOTSTRAP_SEED = 2000, 20261123


def read_priced(path=LEDGER):
    """Every priced row of the current evidence epoch, settled or not."""
    rows = []
    if not Path(path).exists():
        return rows
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("evidence_epoch") == EVIDENCE_EPOCH and priced_evidence(row):
            rows.append(row)
    return rows


def _decimal(odds):
    o = _num(odds)
    if o is None or o == 0:
        return None
    return 1 + o / 100 if o > 0 else 1 + 100 / abs(o)


def calibration_family(path="models/edge_calibration.json"):
    """The family the main calibration used, if the props bundle can't be loaded here."""
    try:
        return json.loads(Path(path).read_text())["markets"]["prop_price"].get("model_family_id")
    except (OSError, KeyError, ValueError, TypeError):
        return None


def eligible(rows, family):
    out, seen = [], set()
    for r in rows:
        raw, mkt = _num(r.get("raw_model_probability")), _num(r.get("market_probability"))
        if (r.get("market") != "PROP" or raw is None or mkt is None or not r.get("date")
                or r.get("sportsbook_key") not in BOOKS
                or not family or r.get("model_family_id") != family):
            continue
        key = (r["date"], " ".join(str(r.get("player")).lower().split()), str(r.get("stat")).upper())
        if key in seen:          # first-observed row only
            continue
        seen.add(key)
        out.append({**r, "_raw": raw, "_mkt": mkt, "_gap": raw - mkt, "_win": r.get("outcome") == "WIN",
                    "_settled": r.get("outcome") in SETTLED})
    return out


def settled(rows):
    return [r for r in rows if r["_settled"]]


def unsettled_counts(rows):
    counts = {}
    for r in rows:
        if not r["_settled"]:
            k = str(r.get("outcome") or "UNKNOWN")
            counts[k] = counts.get(k, 0) + 1
    return counts


def _fade(r):
    """(units, reconstructed) for fading r, or None when no opposite price is known."""
    opp = _num(r.get("opposite_odds"))
    rebuilt = opp is None
    if rebuilt:
        opp = opposite_from_pair(r.get("odds"), r["_mkt"])
    d = _decimal(opp)
    if not d:
        return None
    return (d - 1 if not r["_win"] else -1.0), rebuilt


def _units(r):
    d = _decimal(r.get("odds"))
    return None if not d else (d - 1 if r["_win"] else -1.0)


def _stats(rows):
    """Point estimates used by both record() and the bootstrap."""
    follow = [u for u in (_units(r) for r in rows) if u is not None]
    fades = [f for f in (_fade(r) for r in rows) if f is not None]
    rec = [u for u, rebuilt in fades if not rebuilt]
    return {"win_rate": sum(r["_win"] for r in rows) / len(rows) if rows else None,
            "follow_roi": sum(follow) / len(follow) if follow else None,
            "fade_roi_recorded": sum(rec) / len(rec) if rec else None,
            "fade_roi_all": sum(u for u, _ in fades) / len(fades) if fades else None}


def intervals(rows, draws=BOOTSTRAP_DRAWS, seed=BOOTSTRAP_SEED):
    """95% percentile intervals from resampling whole dates (rows on one date share
    games, injuries and line moves, so they are not independent)."""
    by_date = {}
    for r in rows:
        by_date.setdefault(r["date"], []).append(r)
    dates = sorted(by_date)
    if len(dates) < 2:
        return {}
    rng = random.Random(seed)
    samples = {k: [] for k in ("win_rate", "follow_roi", "fade_roi_recorded", "fade_roi_all")}
    for _ in range(draws):
        boot = [r for d in (rng.choice(dates) for _ in dates) for r in by_date[d]]
        for k, v in _stats(boot).items():
            if v is not None:
                samples[k].append(v)
    out = {}
    for k, vals in samples.items():
        if len(vals) >= draws // 2:
            vals.sort()
            out[k] = [round(vals[int(.025 * (len(vals) - 1))], 4), round(vals[int(.975 * (len(vals) - 1))], 4)]
    return out


def top_per_day(rows, n=PER_DAY):
    picks = []
    for date in sorted({r["date"] for r in rows}):
        day = sorted((r for r in rows if r["date"] == date), key=lambda r: -r["_gap"])
        players = set()
        for r in day:
            p = " ".join(str(r.get("player")).lower().split())
            if p in players:
                continue
            players.add(p)
            picks.append(r)
            if sum(1 for x in picks if x["date"] == date) >= n:
                break
    return picks


def record(rows, with_intervals=False):
    if not rows:
        return {"n": 0}
    n = len(rows)
    wins = sum(r["_win"] for r in rows)
    follow = [u for u in (_units(r) for r in rows) if u is not None]
    fades = [f for f in (_fade(r) for r in rows) if f is not None]
    rec = [u for u, rebuilt in fades if not rebuilt]
    out = {"n": n, "dates": len({r["date"] for r in rows}), "wins": wins, "win_rate": round(wins / n, 4),
           "mean_model_probability": round(sum(r["_raw"] for r in rows) / n, 4),
           "mean_market_probability": round(sum(r["_mkt"] for r in rows) / n, 4),
           "mean_gap": round(sum(r["_gap"] for r in rows) / n, 4),
           "follow_units": round(sum(follow), 2) if follow else None,
           "follow_roi": round(sum(follow) / len(follow), 4) if follow else None,
           # fade at the opposite price actually recorded at the same book and line
           "fade_n_recorded": len(rec),
           "fade_units": round(sum(rec), 2) if rec else None,
           "fade_roi": round(sum(rec) / len(rec), 4) if rec else None,
           # adds rows whose opposite price is rebuilt from the no-vig pair (an estimate)
           "fade_n_reconstructed": len(fades) - len(rec),
           "fade_units_incl_reconstructed": round(sum(u for u, _ in fades), 2) if fades else None,
           "fade_roi_incl_reconstructed": round(sum(u for u, _ in fades) / len(fades), 4) if fades else None}
    if with_intervals:
        out["intervals_95"] = intervals(rows)
    return out


def evidence_status(rows):
    n, d = len(rows), len({r["date"] for r in rows})
    return {"status": "SAMPLE_SUFFICIENT" if n >= MIN_EVIDENCE_ROWS and d >= MIN_EVIDENCE_DATES else "EXPLORATORY",
            "rows": n, "dates": d, "min_rows": MIN_EVIDENCE_ROWS, "min_dates": MIN_EVIDENCE_DATES}


def live_rows(rows, family):
    """DATA_COLLECTION BETs actually issued (same family), first issued row per player/stat/date.
    Filtered before de-duplication: a prop first logged as PASS can be issued later in the day."""
    return eligible([r for r in rows if r.get("bet_tier") == "DATA_COLLECTION" and r.get("decision") == "BET"],
                    family)


def _prob(r, s):
    return min(0.99, max(0.01, r["_mkt"] + s * (r["_raw"] - r["_mkt"])))


def scores(rows, s):
    n = len(rows)
    return {"brier": round(sum((_prob(r, s) - r["_win"]) ** 2 for r in rows) / n, 5),
            "log_loss": round(-sum(math.log(_prob(r, s) if r["_win"] else 1 - _prob(r, s)) for r in rows) / n, 5)}


def fit_shrink(rows):
    def ll(s):
        return sum(math.log(_prob(r, s) if r["_win"] else 1 - _prob(r, s)) for r in rows)
    return max(SHRINK_GRID, key=ll)


def temporal(rows):
    dates = sorted({r["date"] for r in rows})
    info = {"dates": len(dates), "min_dates": MIN_CALIBRATION_DATES, "status": "INSUFFICIENT_DATED_EVIDENCE"}
    if len(dates) < MIN_CALIBRATION_DATES:
        return info
    cut = max(1, int(len(dates) * .8))
    train = [r for r in rows if r["date"] < dates[cut]]
    hold = [r for r in rows if r["date"] >= dates[cut]]
    info.update(train_through=dates[cut - 1], holdout_from=dates[cut], training_rows=len(train), holdout_rows=len(hold),
                full_sample_shrink=fit_shrink(rows))
    if len(train) < MIN_TRAIN or len(hold) < MIN_HOLDOUT:
        info["status"] = "INSUFFICIENT_ROWS"
        return info
    s = fit_shrink(train)
    cand, market, raw = scores(hold, s), scores(hold, 0.0), scores(hold, 1.0)
    beats = cand["brier"] < market["brier"] and cand["log_loss"] < market["log_loss"]
    info.update(status="MODEL_ADDS_INFORMATION" if beats and s > 0 else "MARKET_AS_GOOD_OR_BETTER",
                fitted_shrink=s, holdout_fitted=cand, holdout_market=market, holdout_raw_model=raw,
                holdout_record=record(hold))
    return info


def build(ledger=LEDGER, family=None):
    if family is None:
        family = model_family_id("models/props_models.pkl") or calibration_family()
    raw = read_priced(ledger)
    pool = eligible(raw, family)
    chosen = top_per_day(pool)              # ranked before outcomes are known
    top = settled(chosen)
    live_all = live_rows(raw, family)
    live = settled(live_all)
    live_keys = {(r["date"], r.get("player"), r.get("stat")) for r in live_all}
    live_dates = {r["date"] for r in live_all}
    on_live_dates = [r for r in chosen if r["date"] in live_dates]
    overlap = sum((r["date"], r.get("player"), r.get("stat")) in live_keys for r in on_live_dates)
    return {"generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "research_only": True,
            "rule": f"each date's {PER_DAY} largest raw-model-minus-market gaps, one per player, "
                    "FanDuel/DraftKings/Fanatics, current props model family, ranked among all "
                    "priced rows before outcomes; no availability or portfolio guards",
            "model_family_id": family,
            "selected": len(chosen),
            "selected_unsettled": unsettled_counts(chosen),
            "evidence": evidence_status(top),
            "top10": record(top, with_intervals=True),
            "all_props_same_family": record(settled(pool)),
            "by_gap": {f"{lo:.0%}-{hi:.0%}" if hi < 1 else f"{lo:.0%}+": record([r for r in top if lo <= r["_gap"] < hi])
                       for lo, hi in BUCKETS},
            "by_side": {s: record([r for r in top if r.get("side") == s]) for s in ("OVER", "UNDER")},
            "temporal": temporal(top),
            "live_data_collection": {
                "note": "DATA_COLLECTION BET rows actually issued (availability and one-prop-per-player guards "
                        "applied). Not the same rows as the retrospective top 10.",
                "issued": len(live_all), "unsettled": unsettled_counts(live_all),
                "evidence": evidence_status(live),
                "record": record(live, with_intervals=True),
                "retrospective_overlap": {"retrospective_rows_on_live_dates": len(on_live_dates),
                                          "also_issued_live": overlap}},
            "note": "shrink 0 = market probability, 1 = raw model probability. A fitted shrink above 0 that "
                    "also beats the market on later dates would mean the strongest opinions carry information. "
                    "A win rate well under the market probability is the fade signal. Fade results use recorded "
                    "opposite prices; reconstructed prices are reported separately. Intervals resample whole "
                    "dates. EXPLORATORY means too few rows or dates to act on. Research only: does not change "
                    "calibration, picks or BET decisions."}


def main():
    report = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: report[k] for k in ("top10", "temporal")}, indent=2))


if __name__ == "__main__":
    main()
