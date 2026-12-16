"""Offline AST projection challenger; prior box history, never live publication."""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from game_markets import priced_evidence  # noqa: E402
from minutes_calibration import box_index, game_key, norm, number, pretip, stamp, truth  # noqa: E402

HISTORY_LAG = 2  # calendar days; previous night may not be finalized at forecast time
WINDOW = 10
MIN_GAMES = 5
MIN_MINUTES = 100
ROLE_PRIOR_MIN = 120
SPLIT_MIN = 60
SPLIT_PRIOR_MIN = 180
M2_WEIGHT = .25
SEED = 20261216
PROSPECTIVE_FROM = "2026-12-17"
ARMS = ("v1", "v2", "market_line", "rate_v1_minutes", "rate_m2", "role_m2", "vacancy_m2")


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def team_name(r):
    return norm((r.get("team_location") or "") + " " + (r.get("team_name") or ""))


def game_teams(game):
    parts = str(game or "").split(" @ ")
    return {norm(p) for p in parts} if len(parts) == 2 else set()


def load_day(root, day):
    raw = root / "data/raw"
    bp, sp = raw / f"result_player_box_{day}.csv", raw / f"scores_{day}.csv"
    if not bp.is_file() or not sp.is_file():
        return [], {}
    finals = defaultdict(list)
    for r in read_csv(sp):
        if (r.get("game_date") == day and r.get("game_id") and
                (truth(r.get("is_final")) or r.get("status") == "STATUS_FINAL")):
            finals[str(r["game_id"])].append(r)
    finals = {k: v[0] for k, v in finals.items() if len(v) == 1}
    # Reject ambiguous duplicate player IDs and mismatched team identities.
    by_key = defaultdict(list)
    for r in read_csv(bp):
        g = finals.get(str(r.get("game_id")))
        if not g or r.get("game_date") != day or not r.get("player_id") or not norm(r.get("player_name")):
            continue
        if r.get("home_away") not in ("home", "away") or team_name(r) != norm(g.get(r["home_away"] + "_team")):
            continue
        by_key[(r["game_id"], r["player_id"])].append(r)
    boxes = [v[0] for v in by_key.values() if len(v) == 1]
    return boxes, finals


def played(r):
    m, a = number(r.get("minutes")), number(r.get("ast"))
    return not truth(r.get("did_not_play")) and m is not None and 0 < m <= 70 and a is not None and a >= 0


def totals(rows):
    return sum(number(r["ast"]) for r in rows), sum(number(r["minutes"]) for r in rows)


class PriorHistory:
    def __init__(self, boxes):
        self.by_name = defaultdict(list)
        self.by_game_team = defaultdict(list)
        for r in boxes:
            self.by_name[norm(r.get("player_name"))].append(r)
            self.by_game_team[(r["game_id"], team_name(r))].append(r)

    def features(self, forecast):
        """All identities and rates are resolved before accessing target results."""
        generated = stamp(forecast.get("prediction_generated_at_utc"))
        if generated is None:
            return None, "INVALID_TIMESTAMPS"
        asof_day = min(date.fromisoformat(forecast["date"]), generated.astimezone(ZoneInfo("America/New_York")).date())
        cutoff = (asof_day - timedelta(days=HISTORY_LAG)).isoformat()
        prior = [r for r in self.by_name.get(norm(forecast.get("player")), [])
                 if r["game_date"] <= cutoff]
        if len({r["player_id"] for r in prior}) != 1:
            return None, "UNKNOWN_OR_AMBIGUOUS_PRIOR_PLAYER"
        prior = sorted(prior, key=lambda r: (r["game_date"], r["game_id"]))
        eligible = [r for r in prior if played(r)]
        if not eligible:
            return None, "NO_PRIOR_PLAY"
        team = team_name(eligible[-1])
        if team not in game_teams(forecast.get("game")):
            return None, "PRIOR_TEAM_NOT_IN_MATCHUP"
        # Use current-team appearances only; never join the target box for features.
        recent = [r for r in eligible if team_name(r) == team][-WINDOW:]
        assists, minutes = totals(recent)
        if len(recent) < MIN_GAMES or minutes < MIN_MINUTES:
            return None, "INSUFFICIENT_PRIOR_MINUTES"
        rate = assists / minutes
        role = str(forecast.get("projected_role") or "")
        role_set = [r for r in recent if str(r.get("starter")).lower() in ("true", "false", "1", "0", "yes", "no")
                    and truth(r.get("starter")) == (role == "STARTER")] if role in ("STARTER", "BENCH") else []
        ra, rm = totals(role_set)
        role_rate = (ra + ROLE_PRIOR_MIN * rate) / (rm + ROLE_PRIOR_MIN)
        donor_names = {norm(n) for n in str(forecast.get("vacancy_sources") or "").split("|") if norm(n)}
        effects = []
        for donor in sorted(donor_names):
            if donor == norm(forecast.get("player")):
                continue
            # Explicit past DNP or played rows only: absent box rows are unknown.
            # Use same-team history within recent recipient appearances.
            with_rows, without_rows, ids = [], [], set()
            for r in recent:
                matches = [p for p in self.by_game_team[(r["game_id"], team)]
                           if norm(p.get("player_name")) == donor and p["game_date"] <= cutoff]
                if len(matches) != 1:
                    continue
                p = matches[0]
                ids.add(p["player_id"])
                if truth(p.get("did_not_play")):
                    without_rows.append(r)
                elif played(p):
                    with_rows.append(r)
            if len(ids) != 1:
                continue
            wa, wm = totals(with_rows)
            oa, om = totals(without_rows)
            if wm < SPLIT_MIN or om < SPLIT_MIN:
                continue
            # Compare the explicit-DNP rate with played rate; damp tiny split
            # samples and average donor contrasts instead of stacking them.
            confidence = min(wm, om) / (min(wm, om) + SPLIT_PRIOR_MIN)
            effects.append(confidence * (oa / om - wa / wm))
        adjustment = max(-.20 * role_rate, min(.20 * role_rate, mean(effects))) if effects else 0.0
        return {"player_id": eligible[-1]["player_id"], "team": team, "prior_games": len(recent),
                "prior_minutes": minutes, "rate": rate, "role_rate": role_rate,
                "role_minutes": rm, "vacancy_rate": max(0.0, role_rate + adjustment),
                "donors_recorded": len(donor_names), "donors_supported": len(effects)}, None


def poisson_side(mu, line, side):
    """Half-point totals only; Poisson is a diagnostic, not calibrated pricing."""
    if not (0 <= mu <= 100 and 0 <= line <= 100 and line % 1 == .5 and side in ("OVER", "UNDER")):
        return None
    term = math.exp(-mu)
    under = term
    for i in range(1, math.floor(line) + 1):
        term *= mu / i
        under += term
    return min(1.0, max(0.0, 1 - under if side == "OVER" else under))


def projection_row(r, history):
    """Only pre-tip ledger values and lagged history determine challengers."""
    if r.get("outcome") not in ("WIN", "LOSS"):
        return None, "NOT_BINARY_GRADED"
    if r.get("decision") not in ("BET", "PASS") or not priced_evidence(r):
        return None, "UNPRICED"
    tip, graded = stamp(r.get("commence_time")), stamp(r.get("graded_at_utc"))
    if not pretip(r.get("prediction_generated_at_utc"), r.get("commence_time")) or not graded or graded <= tip:
        return None, "INVALID_TIMESTAMPS"
    pm, base, pred, v2, line = (number(r.get(k)) for k in
        ("projected_minutes", "base_projected_minutes", "projection", "v2_projection", "line"))
    if any(v is None or v < 0 for v in (pm, base, pred, line)) or not 0 < pm <= 48 or not 0 < base <= 48:
        return None, "INVALID_PROJECTION"
    if v2 is not None and v2 < 0:
        v2 = None
    f, reason = history.features(r)
    if reason:
        return None, reason
    m2 = base + M2_WEIGHT * (pm - base)
    projections = {"v1": pred, "v2": v2, "market_line": line,
                   "rate_v1_minutes": f["rate"] * pm, "rate_m2": f["rate"] * m2,
                   "role_m2": f["role_rate"] * m2, "vacancy_m2": f["vacancy_rate"] * m2}
    probabilities = {k: poisson_side(projections[k], line, r["side"]) for k in ARMS[3:]}
    for k, source in (("raw_v1", "raw_model_probability"), ("market", "market_probability"), ("published_v1", "model_probability")):
        p = number(r.get(source))
        probabilities[k] = p if p is not None and 0 <= p <= 1 else None
    return {"date": r["date"], "predictions": projections, "probabilities": probabilities,
            "role": r.get("projected_role") or "UNKNOWN", "features": f}, None


def grade(r, row, boxes, finals):
    b = boxes.get(game_key(r.get("game"), r.get("player")))
    if not b or str(b.get("game_id")) not in finals or not played(b):
        return None, "MISSING_FINAL_BOX_OR_DNP"
    # Verify lagged identity and team, not retroactively infer them from outcome.
    if (b.get("player_id"), team_name(b)) != (row["features"]["player_id"], row["features"]["team"]):
        return None, "IDENTITY_OR_TEAM_MISMATCH"
    actual, line = number(b["ast"]), row["predictions"]["market_line"]
    if actual != number(r.get("actual")) or line == actual:
        return None, "STAT_OR_GRADE_MISMATCH"
    win = actual > line if r["side"] == "OVER" else actual < line
    if win != (r["outcome"] == "WIN"):
        return None, "STAT_OR_GRADE_MISMATCH"
    return {**row, "actual": actual, "win": int(win)}, None


def collect(root, start, end, epoch, family):
    raw = root / "data/raw"
    days = {}
    history = []
    for path in sorted(raw.glob("result_player_box_*.csv")):
        day = path.stem.removeprefix("result_player_box_")
        if day <= end:
            boxes, finals = load_day(root, day)
            days[day] = (box_index(boxes, day), finals)
            history.extend(boxes)
    prior = PriorHistory(history)
    groups = defaultdict(list)
    with (root / "data/history/nba_forward_predictions.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            r = json.loads(line)
            if (r.get("market") == "PROP" and r.get("stat") == "AST"
                    and r.get("evidence_epoch") == epoch and r.get("model_family_id") == family
                    and start <= str(r.get("date")) <= end):
                groups[(r["date"], *game_key(r.get("game"), r.get("player")))].append(r)
    counts = Counter()
    eligible = []
    for _, group in sorted(groups.items()):
        counts["candidate_rows"] += len(group)
        if len(group) != 1:
            counts["AMBIGUOUS_FORECAST"] += len(group)
            continue
        r = group[0]
        row, reason = projection_row(r, prior)
        if not reason:
            row, reason = grade(r, row, *days.get(r["date"], ({}, {})))
        if reason:
            counts[reason] += 1
        else:
            eligible.append(row)
            counts["included"] += 1
    return eligible, dict(counts)


def error(rows, arm):
    vals = [r["predictions"][arm] - r["actual"] for r in rows]
    return {"mae": mean(map(abs, vals)), "bias": mean(vals), "rmse": math.sqrt(mean(x*x for x in vals))}


def paired(rows, arm, control, draws=2000, metric="mae"):
    blocks = defaultdict(list)
    for r in rows:
        if metric == "mae":
            delta = abs(r["predictions"][arm] - r["actual"]) - abs(r["predictions"][control] - r["actual"])
        elif metric == "brier":
            delta = (r["probabilities"][arm] - r["win"])**2 - (r["probabilities"][control] - r["win"])**2
        elif metric == "log_loss":
            def loss(p):
                return -math.log(max(.01, min(.99, p if r["win"] else 1-p)))
            delta = loss(r["probabilities"][arm]) - loss(r["probabilities"][control])
        else:
            raise ValueError("unknown metric")
        blocks[r["date"]].append(delta)
    blocks = [(sum(v), len(v)) for _, v in sorted(blocks.items())]
    delta = sum(s for s, _ in blocks) / sum(n for _, n in blocks)
    ci = None
    if len(blocks) >= 2:
        rng = random.Random(SEED)
        samples = []
        for _ in range(draws):
            sample = rng.choices(blocks, k=len(blocks))
            samples.append(sum(s for s, _ in sample) / sum(n for _, n in sample))
        samples.sort()
        ci = [samples[int(.025*(draws-1))], samples[int(.975*(draws-1))]]
    return {"delta_" + metric: delta, "ci95": ci}


def summarize(rows, intervals=False):
    if not rows:
        return {"n": 0}
    # V2 may be unavailable; keep main comparisons on all eligible rows and
    # publish the V2 comparison on its explicit common subset.
    arms = [x for x in ARMS if x != "v2"]
    result = {"n": len(rows), "dates": len({r["date"] for r in rows}),
              "projection": {a: error(rows, a) for a in arms},
              "role_supported": sum(r["features"]["role_minutes"] > 0 for r in rows),
              "vacancy_recorded": sum(r["features"]["donors_recorded"] > 0 for r in rows),
              "vacancy_supported": sum(r["features"]["donors_supported"] > 0 for r in rows)}
    v2 = [r for r in rows if r["predictions"]["v2"] is not None]
    result["v2_common"] = {"n": len(v2), "projection": {a: error(v2, a) for a in ARMS} if v2 else {}}
    pkeys = ("market", "raw_v1", "published_v1", *ARMS[3:])
    prob = [r for r in rows if all(r["probabilities"][p] is not None for p in pkeys)]
    result["probability_common"] = {"n": len(prob), "scores": {}}
    for key in pkeys:
        if prob:
            result["probability_common"]["scores"][key] = {
                "brier": mean((r["probabilities"][key] - r["win"])**2 for r in prob),
                "log_loss": mean(-math.log(max(.01, min(.99, r["probabilities"][key] if r["win"] else 1-r["probabilities"][key]))) for r in prob)}
    if intervals:
        result["paired_date_bootstrap"] = {a: {c: paired(rows, a, c) for c in ("v1", "market_line")} for a in ARMS[3:]}
        result["v2_common"]["paired_date_bootstrap"] = {a: paired(v2, a, "v2") for a in ARMS[3:]} if v2 else {}
        result["probability_common"]["paired_date_bootstrap"] = {
            a: {m: paired(prob, a, "market", metric=m) for m in ("brier", "log_loss")}
            for a in ARMS[3:]} if prob else {}
    return result


def audit(root, start, end, epoch, family):
    if start < PROSPECTIVE_FROM <= end:
        raise ValueError("Do not mix discovery and prospective dates")
    rows, counts = collect(root, start, end, epoch, family)
    dates = sorted({r["date"] for r in rows})
    cutoff = dates[math.floor(.8*len(dates))] if len(dates) > 1 else None
    return {"policy": "SHADOW_REPLAY_ONLY", "period": "FUTURE_DATE_REPLAY" if start >= PROSPECTIVE_FROM else "DISCOVERY",
            "start": start, "end": end, "epoch": epoch, "family": family, "coverage": counts,
            "overall": summarize(rows, True),
            "early_block": summarize([r for r in rows if cutoff and r["date"] < cutoff], True),
            "later_block": {"from": cutoff, **summarize([r for r in rows if cutoff and r["date"] >= cutoff], True)},
            "vacancy_supported": summarize([r for r in rows if r["features"]["donors_supported"] > 0], True),
            "limitations": ["Two-calendar-day lag on finalized archives mitigates timing risk but does not certify historical publication timestamps or revisions.",
                            "Archived vacancy source is V1 donation metadata; lack of a donor box row is unknown, not DNP.",
                            "Role and absence rates are descriptive, not causal; Poisson is uncalibrated.",
                            "No claim of a live recorded challenger forecast; retrospective dates are discovery only. Future-date replay is not timestamp-certified prospective evidence."]}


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
