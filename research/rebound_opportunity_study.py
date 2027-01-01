"""Read-only, fixed rebound opportunity diagnostic on archived V1 forecasts.

No collectors, fitting, probability generation, production publication or writes.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import sqlite3
import statistics
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from minutes_calibration import box_index, norm, number, pretip, stamp, truth

PROSPECTIVE_FROM = "2026-12-25"
TEAM_WINDOW = 5
PLAYER_WINDOW = 10
PLAYER_MIN_GAMES = 5
PLAYER_MIN_MINUTES = 100
BOOTSTRAP_DRAWS = 2000
SEED = 20261224
MIN_REVIEW_DATES = 14
MIN_REVIEW_ROWS = 500
CONTROLS = ("v1", "prior_rate")
CANDIDATE = "opportunity"
INCREMENTAL = "v1_context"


def iso_day(value):
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("Use exact YYYY-MM-DD dates")
    return value


def valid_count(v):
    return v is not None and math.isfinite(v) and v >= 0


def last_games(rows, day, window):
    """No same-day or future rows; ambiguous dates fail closed."""
    selected = sorted((r for r in rows if r["game_date"] < day),
                      key=lambda r: r["game_date"])[-window:]
    if len({r["game_date"] for r in selected}) != len(selected):
        return None
    return selected


def team_rate(rows):
    """Pooled team box opportunities / actual game minutes."""
    if rows is None or len(rows) != TEAM_WINDOW:
        return None
    if not all(r["player_context_complete"] == 1
               and valid_count(r["game_minutes"]) and r["game_minutes"] >= 48
               and valid_count(r["oreb_chances"]) and valid_count(r["dreb_chances"])
               for r in rows):
        return None
    minutes = sum(r["game_minutes"] for r in rows)
    return (sum(r["oreb_chances"] for r in rows)/minutes,
            sum(r["dreb_chances"] for r in rows)/minutes)


def player_rates(rows):
    """Use identical valid games for opportunity and minutes-only comparators."""
    if rows is None:
        return None
    valid = []
    for r in rows:
        if not all(valid_count(r[k]) for k in ("oreb", "dreb", "reb", "minutes",
                                              "oreb_chances_on_est", "dreb_chances_on_est")):
            continue
        if (r["minutes"] <= 0 or r["oreb"] + r["dreb"] != r["reb"]
                or r["oreb_chances_on_est"] < r["oreb"]
                or r["dreb_chances_on_est"] < r["dreb"]):
            continue
        valid.append(r)
    mins = sum(r["minutes"] for r in valid)
    o = sum(r["oreb_chances_on_est"] for r in valid)
    d = sum(r["dreb_chances_on_est"] for r in valid)
    if len(valid) < PLAYER_MIN_GAMES or mins < PLAYER_MIN_MINUTES or o <= 0 or d <= 0:
        return None
    return {"off_share": sum(r["oreb"] for r in valid)/o,
            "def_share": sum(r["dreb"] for r in valid)/d,
            "reb_per_min": sum(r["reb"] for r in valid)/mins,
            "player_games": len(valid), "player_minutes": mins}


class History:
    def __init__(self, teams, players):
        self.teams = defaultdict(list)
        self.players = defaultdict(list)
        self.names = defaultdict(list)
        for r in teams:
            self.teams[norm(r["team"])].append(r)
        for r in players:
            self.names[norm(r["player"])].append(r)
            self.players[(str(r["player_id"]), str(r["team_id"]))].append(r)

    def features(self, day, game, player, minutes):
        """No target-game identity, availability, box, position or actuals as input."""
        sides = str(game).split(" @ ")
        if len(sides) != 2 or norm(sides[0]) == norm(sides[1]):
            return None, "invalid_matchup"
        if not valid_count(minutes) or minutes <= 0 or minutes > 48:
            return None, "invalid_projected_minutes"
        by_name = [r for r in self.names[norm(player)] if r["game_date"] < day]
        ids = {str(r["player_id"]) for r in by_name}
        if len(ids) != 1:
            return None, "unknown_or_ambiguous_prior_player"
        latest = max(r["game_date"] for r in by_name)
        last = [r for r in by_name if r["game_date"] == latest]
        if len(last) != 1:
            return None, "ambiguous_recent_team"
        last = last[0]
        player_team = norm(last["team"])
        names = [norm(t) for t in sides]
        if player_team not in names:
            return None, "prior_team_not_in_matchup"
        opp = names[1-names.index(player_team)]
        own_id = str(last["team_id"])
        prior_team = [r for r in self.teams[player_team] if r["game_date"] < day]
        prior_opp = [r for r in self.teams[opp] if r["game_date"] < day]
        if {str(r["team_id"]) for r in prior_team} != {own_id} or len({str(r["team_id"]) for r in prior_opp}) != 1:
            return None, "unknown_or_ambiguous_prior_team"
        own = team_rate(last_games(prior_team, day, TEAM_WINDOW))
        other = team_rate(last_games(prior_opp, day, TEAM_WINDOW))
        if own is None or other is None:
            return None, "missing_team_opportunity_context"
        history = last_games(self.players[(next(iter(ids)), own_id)], day, PLAYER_WINDOW)
        profile = player_rates(history)
        if profile is None:
            return None, "missing_player_opportunity_context"
        # Offensive opportunities for one side correspond to defensive
        # opportunities for the opponent. Equal-weight, prior-only aggregation.
        expected_off = (own[0] + other[1])/2
        expected_def = (own[1] + other[0])/2
        return {**profile, "team": player_team, "player_id": next(iter(ids)),
                "position": last["position"] or "UNKNOWN", "expected_off_per_min": expected_off,
                "expected_def_per_min": expected_def,
                "prior_rate": profile["reb_per_min"]*minutes,
                "opportunity": minutes*(profile["off_share"]*expected_off +
                                        profile["def_share"]*expected_def)}, None


def read_history(db, season):
    """Read SQLite without creating files or changing the warehouse."""
    path = Path(db).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as con:
        con.execute("PRAGMA query_only=ON")
        con.row_factory = sqlite3.Row
        meta = dict(con.execute("SELECT key,value FROM metadata"))
        if not meta.get("version", "").startswith("NBA_METRICS_WAREHOUSE_V1"):
            raise ValueError("Unsupported warehouse version")
        args = (season, "regular")
        team = [dict(r) for r in con.execute(
            "SELECT game_date,team_id,team,game_minutes,player_context_complete,"
            "oreb_chances,dreb_chances FROM team_game WHERE season=? AND phase=?", args)]
        player = [dict(r) for r in con.execute(
            "SELECT game_date,team_id,team,player_id,player,position,minutes,oreb,dreb,reb,"
            "oreb_chances_on_est,dreb_chances_on_est FROM player_game WHERE season=? AND phase=?", args)]
    if not team or not player:
        raise ValueError("Warehouse has no regular-season history for requested season")
    return History(team, player), meta


def select_forecasts(rows, day):
    """Take the last valid pre-tip timestamp first; never select by grade."""
    by_key = defaultdict(list)
    counts = Counter()
    for r in rows:
        if r.get("market") != "PROP" or r.get("stat") != "REB" or r.get("date") != day:
            continue
        counts["rebound_archive_rows"] += 1
        gen = r.get("execution_generated_at_utc") or r.get("prediction_generated_at_utc")
        if not pretip(gen, r.get("commence_time")) or not norm(r.get("game")) or not norm(r.get("player")):
            counts["invalid_timestamp_or_identity"] += 1
            continue
        by_key[(norm(r["game"]), norm(r["player"]))].append((stamp(gen), r))
    selected = {}
    for key, items in by_key.items():
        latest = max(t for t, _ in items)
        rs = [r for t, r in items if t == latest]
        fields = ("projection", "projected_minutes")
        if any(len({number(r.get(f)) for r in rs}) != 1 for f in fields):
            counts["conflicting_latest_snapshot"] += 1
            continue
        r = sorted(rs, key=lambda r: (str(r.get("execution_snapshot_id", "")),
                                      str(r.get("prediction_id", ""))))[0]
        if not valid_count(number(r.get("projection"))):
            counts["invalid_projection"] += 1
            continue
        selected[key] = r
    counts["selected"] = len(selected)
    return selected, counts


def grade(box):
    if box is None:
        return None, "missing_or_ambiguous_actual"
    minutes, reb = number(box.get("minutes")), number(box.get("reb"))
    if truth(box.get("did_not_play")) or minutes == 0:
        return None, "dnp_or_zero_minutes"
    if minutes is None or minutes <= 0 or not valid_count(reb) or not reb.is_integer():
        return None, "invalid_actual"
    return reb, None


def regular_game_index(path, season):
    """Schedule type is a post-selection eligibility check, not a feature."""
    games = {}
    with path.open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            game_id = r.get("game_id")
            if not game_id:
                continue
            value = (r.get("game_date"), str(r.get("season")) == str(season)
                     and str(r.get("season_type")) == "2")
            games[game_id] = value if game_id not in games else None
    return games


def grade_identity(feature, box):
    return (feature["player_id"] == str(box.get("player_id"))
            and feature["team"] == norm(f'{box.get("team_location", "")} {box.get("team_name", "")}'))


def metrics(rows, key):
    errors = [r[key] - r["actual"] for r in rows]
    n = len(errors)
    return {"n": n, "mae": statistics.mean(map(abs, errors)) if n else None,
            "bias": statistics.mean(errors) if n else None,
            "rmse": math.sqrt(statistics.mean(e*e for e in errors)) if n else None}


def paired_ci(rows, candidate, control, draws=BOOTSTRAP_DRAWS):
    blocks = defaultdict(lambda: [0., 0])
    for r in rows:
        v = blocks[r["date"]]
        v[0] += abs(r[candidate]-r["actual"]) - abs(r[control]-r["actual"])
        v[1] += 1
    days = sorted(blocks)
    if not days:
        return {"dates": 0, "difference": None, "ci95": None}
    diff = sum(v[0] for v in blocks.values())/len(rows)
    if len(days) < 2:
        return {"dates": len(days), "difference": diff, "ci95": None}
    rng = random.Random(SEED)
    samples = []
    for _ in range(draws):
        chosen = [blocks[rng.choice(days)] for _ in days]
        samples.append(sum(v[0] for v in chosen)/sum(v[1] for v in chosen))
    samples.sort()
    return {"dates": len(days), "difference": diff,
            "ci95": [samples[int(.025*draws)], samples[int(.975*draws)-1]]}


def incremental_rows(rows):
    """Context-only perturbation; same numerator/denominator, unchanged V1 minutes."""
    result = []
    for r in rows:
        if r["prior_rate"] <= 0:
            continue
        ratio = r["opportunity"]/r["prior_rate"]
        if math.isfinite(ratio) and ratio >= 0 and math.isfinite(r["v1"]*ratio):
            result.append({**r, INCREMENTAL: r["v1"]*ratio})
    return result


def summarize(rows):
    return {"n": len(rows), "dates": len({r["date"] for r in rows}),
            "metrics": {k: metrics(rows, k) for k in (*CONTROLS, CANDIDATE)},
            "paired": {k: paired_ci(rows, CANDIDATE, k) for k in CONTROLS}}


def summarize_incremental(rows):
    subset = incremental_rows(rows)
    return {"n": len(subset), "dates": len({r["date"] for r in subset}),
            "metrics": {k: metrics(subset, k) for k in ("v1", INCREMENTAL)},
            "paired": paired_ci(subset, INCREMENTAL, "v1")}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(root, db, start, end, season=2026):
    start, end = iso_day(start), iso_day(end)
    if end < start or (date.fromisoformat(end)-date.fromisoformat(start)).days > 119:
        raise ValueError("Require ordered range of at most 120 calendar days")
    if start < PROSPECTIVE_FROM <= end:
        raise ValueError("Separate exploratory and prospective ranges")
    period = "PROSPECTIVE" if start >= PROSPECTIVE_FROM else "EXPLORATORY"
    history, meta = read_history(db, season)
    if iso_day(meta["as_of_exclusive"]) < end:
        raise ValueError("Warehouse cutoff predates requested end; rebuild from completed archives")
    schedule = root/"data/raw"/f"espn_current_schedule_{season}.csv"
    regular = regular_game_index(schedule, season)
    paired, all_graded, coverage = [], [], []
    date_ = date.fromisoformat(start)
    while date_.isoformat() <= end:
        d = date_.isoformat()
        execution = root/"data/tracking/execution_daily"/f"{d}.json"
        actual = root/"data/raw"/f"result_player_box_{d}.csv"
        counts = Counter()
        record = {"date": d}
        if not execution.is_file():
            counts["missing_execution_file"] += 1
        else:
            record["execution_sha256"] = sha256(execution)
            chosen, sc = select_forecasts(json.loads(execution.read_text(encoding="utf-8"))["rows"], d)
            counts.update(sc)
            # Produce all feature decisions before opening the target-day box.
            features = {key: history.features(d, r["game"], r["player"],
                                              number(r.get("projected_minutes")))
                        for key, r in chosen.items()}
            if chosen and not actual.is_file():
                counts["missing_actual_file"] += 1
            elif chosen:
                record["actual_sha256"] = sha256(actual)
                with actual.open(newline="", encoding="utf-8") as f:
                    boxes = box_index(csv.DictReader(f), d)
                for key, r in chosen.items():
                    b = boxes.get(key)
                    observed, reason = grade(b)
                    if reason:
                        counts[reason] += 1
                        continue
                    if regular.get(b.get("game_id")) != (d, True):
                        counts["unknown_or_nonregular_schedule"] += 1
                        continue
                    base = {"date": d, "v1": number(r["projection"]), "actual": observed}
                    all_graded.append(base)
                    counts["graded_v1"] += 1
                    feature, reason = features[key]
                    if reason:
                        counts[reason] += 1
                    elif not grade_identity(feature, b):
                        counts["actual_team_or_id_mismatch"] += 1
                    else:
                        paired.append({**base, **feature})
                        counts["matched_comparison"] += 1
        coverage.append({**record, "counts": dict(counts)})
        date_ += timedelta(days=1)
    result = summarize(paired)
    incremental = summarize_incremental(paired)
    gate = (period == "PROSPECTIVE" and result["dates"] >= MIN_REVIEW_DATES
            and result["n"] >= MIN_REVIEW_ROWS
            and all(v["ci95"] is not None and v["ci95"][1] < 0 for v in result["paired"].values()))
    incremental_gate = (period == "PROSPECTIVE" and incremental["dates"] >= MIN_REVIEW_DATES
                        and incremental["n"] >= MIN_REVIEW_ROWS
                        and incremental["paired"]["ci95"] is not None
                        and incremental["paired"]["ci95"][1] < 0)
    return {"policy": "READ_ONLY_NO_PRODUCTION_AUTHORITY",
            "period": period, "start": start, "end": end, "season": season,
            "warehouse_metadata": meta, "schedule_sha256": sha256(schedule), "coverage": coverage,
            "totals": dict(sum((Counter(x["counts"]) for x in coverage), Counter())),
            "all_graded_v1": metrics(all_graded, "v1"), "matched": result,
            "incremental": incremental,
            "position": {p: summarize([r for r in paired if r["position"] == p])
                         for p in sorted({r["position"] for r in paired})},
            "position_incremental": {p: summarize_incremental([r for r in paired if r["position"] == p])
                         for p in sorted({r["position"] for r in paired})},
            "eligible_for_review_only": gate,
            "incremental_eligible_for_review_only": incremental_gate,
            "limitations": ["Retrospective date-filtered latest archive, not point-in-time versions.",
                            "Conditional on played games with matched prior context.",
                            "Team box estimated exposure, not tracking or true on-floor chances.",
                            "No probability, price, availability or model changes."]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=Path("."))
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--season", type=int, default=2026)
    a = p.parse_args()
    print(json.dumps(run(a.root, a.db, a.start, a.end, a.season), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
