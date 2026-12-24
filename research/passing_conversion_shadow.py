"""Retrospective aggregate tracking discovery, not a live or forward-test signal.

Manually dated NBA totals are compared with existing ESPN final boxes and frozen
forecast rows. This cannot prove historical availability of the retrieved totals.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from statistics import mean
from pathlib import Path
from zoneinfo import ZoneInfo

from research.passing_tracking_audit import _key, _number
from research.passing_source_authorization import require_authorized_tracking

MIN_GP = 5
MIN_MIN = 100
LAG_DAYS = 2
WINDOW_DAYS = 13
PRIOR_AST = 10
PRIOR_OPPORTUNITIES = 20
EASTERN = ZoneInfo("America/New_York")
ARMS = ("v1", "v2", "market_line", "raw_ast_rate", "opportunity_shrunk")


def _name(value):
    return _key(value, "X")[0]


def _utc(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("timezone required")
    return t


def _played(row):
    if row["did_not_play"].lower() not in ("true", "false"):
        raise ValueError("invalid DNP flag")
    return row["did_not_play"].lower() == "false"


def window(slate):
    target = date.fromisoformat(slate)
    end = target - timedelta(days=LAG_DAYS)
    start = end - timedelta(days=WINDOW_DAYS - 1)
    return start.isoformat(), end.isoformat()


def _game_keys(target_boxes, slate):
    games = defaultdict(lambda: defaultdict(set))
    for row in target_boxes:
        if row["game_date"] != slate or row["home_away"] not in ("home", "away"):
            raise ValueError("incorrect target date or team side")
        team = _name(row["team_location"] + " " + row["team_name"])
        games[row["game_id"]][row["home_away"]].add(team)
    result = {}
    for gid, sides in games.items():
        if set(sides) != {"away", "home"} or any(len(v) != 1 for v in sides.values()):
            raise ValueError("ambiguous game teams")
        result[gid] = (next(iter(sides["away"])), next(iter(sides["home"])))
    return result


def replay(tracking, prior_boxes, target_boxes, forecasts, slate):
    start, end = window(slate)
    observed = defaultdict(list)
    for row in tracking:
        observed[_name(row["player_name"])].append(row)
    hist = defaultdict(list)
    for row in prior_boxes:
        if not start <= row["game_date"] <= end:
            raise ValueError("prior boxes outside frozen history window")
        if _played(row):
            hist[_name(row["player_name"])].append(row)
    games = _game_keys(target_boxes, slate)
    by_target = defaultdict(list)
    for row in target_boxes:
        by_target[(_name(row["player_name"]), games[row["game_id"]])].append(row)
    targets = [f for f in forecasts if f.get("date") == slate and f.get("market") == "PROP" and f.get("stat") == "AST"]
    grouped = defaultdict(list)
    errors = Counter()
    for f in targets:
        try:
            game = tuple(_name(p) for p in f["game"].split(" @ "))
            if len(game) != 2:
                raise ValueError("invalid game")
            grouped[(_name(f["player"]), game)].append(f)
        except (KeyError, ValueError, TypeError, AttributeError):
            errors["invalid_forecast"] += 1
    rows = []
    for (name, game), group in grouped.items():
        if len(group) != 1:
            errors["ambiguous_forecast"] += len(group)
            continue
        f = group[0]
        if len(observed[name]) != 1:
            errors["missing_or_ambiguous_tracking"] += 1
            continue
        t = observed[name][0]
        try:
            if t["history_start"] != start or t["history_end"] != end:
                raise ValueError("wrong tracking window")
            team = _key(t["player_name"], t["team_abbr"])[1]
            n = _number(t["gp"], True)
            mins = _number(t["minutes"])
            ast = _number(t["ast"], True)
            pot = _number(t["potential_ast"], True)
            past = hist[name]
            ids = {r["player_id"] for r in past}
            unique_games = {(r["game_id"], r["player_id"]) for r in past}
            teams = {_key(r["player_name"], r["team_abbr"])[1] for r in past}
            if len(ids) != 1 or "" in ids or teams != {team} or len(unique_games) != len(past):
                errors["prior_identity"] += 1
                continue
            box_ast = sum(_number(r["ast"], True) for r in past)
            box_min = sum(_number(r["minutes"]) for r in past)
            # Both displayed totals and per-game ESPN minutes are integer rounded.
            if n != len(past) or ast != box_ast or abs(mins - box_min) > (n + 1) / 2:
                errors["prior_coverage_mismatch"] += 1
                continue
            if n < MIN_GP or mins < MIN_MIN:
                errors["insufficient_history"] += 1
                continue
            if not 0 < pot or ast > pot:
                errors["invalid_conversion"] += 1
                continue
            generated = _utc(f["prediction_generated_at_utc"])
            tip = _utc(f["commence_time"])
            if (generated >= tip or generated.astimezone(EASTERN).date().isoformat() != slate
                    or tip.astimezone(EASTERN).date().isoformat() != slate):
                errors["not_pretip"] += 1
                continue
            projected = _number(f["projected_minutes"])
            if not 0 < projected <= 70:
                raise ValueError("invalid projected minutes")

            # Only past observations and the frozen projection enter these arms.
            predictions = {
                "v1": _number(f["projection"]), "v2": _number(f["v2_projection"]),
                "market_line": _number(f["line"]),
                "raw_ast_rate": projected * ast / mins,
                "opportunity_shrunk": projected * pot / mins * (ast + PRIOR_AST) / (pot + PRIOR_OPPORTUNITIES),
            }
            target = by_target[(name, game)]
            if len(target) != 1 or not _played(target[0]) or target[0]["player_id"] not in ids or _key(target[0]["player_name"], target[0]["team_abbr"])[1] != team:
                errors["target_identity_or_missing"] += 1
                continue
            b = target[0]
            actual = _number(b["ast"], True)
            rows.append({"player": f["player"], "game": f["game"], "player_id": b["player_id"],
                         "game_id": b["game_id"], "actual": actual, "predictions": predictions,
                         "prior_gp": n, "prior_minutes": mins, "box_prior_minutes": box_min,
                         "prior_ast": ast, "prior_potential_ast": pot, "projected_minutes": projected})
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            errors["invalid_input"] += 1
    metrics = {}
    for arm in ARMS:
        metrics[arm] = {"mae": mean(abs(r["predictions"][arm] - r["actual"]) for r in rows),
                        "bias": mean(r["predictions"][arm] - r["actual"] for r in rows)} if rows else None
    return {"status": "DISCOVERY_ONLY" if rows else "INSUFFICIENT_DATA", "date": slate,
            "history_start": start, "history_end": end, "forecasts": len(targets), "matched": len(rows),
            "games": len({r["game_id"] for r in rows}), "skips": dict(errors), "metrics": metrics,
            "rows": rows, "historical_availability_verified": False, "promotion_allowed": False}


def _csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--date", required=True)
    p.add_argument("--tracking", required=True)
    p.add_argument("--source-manifest", required=True, help="Verified source rights, owner approval, and exact input hash")
    p.add_argument("--box-dir", required=True, type=Path)
    p.add_argument("--ledger", required=True, type=Path)
    args = p.parse_args()
    try:
        require_authorized_tracking(args.source_manifest, args.tracking)
    except ValueError as exc:
        p.error(str(exc))
    start, end = map(date.fromisoformat, window(args.date))
    history = []
    for i in range((end - start).days + 1):
        day = (start + timedelta(days=i)).isoformat()
        source = _csv(args.box_dir / f"result_player_box_{day}.csv")
        if any(row["game_date"] != day for row in source):
            raise ValueError(f"wrong date in {day} file")
        history.extend(source)
    target = _csv(args.box_dir / f"result_player_box_{args.date}.csv")
    with args.ledger.open(encoding="utf-8") as f:
        forecasts = [json.loads(line) for line in f if line.strip()]
    result = replay(_csv(args.tracking), history, target, forecasts, args.date)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["matched"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
