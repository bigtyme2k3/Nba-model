"""Compare captured final availability with pre-tip forecasts, without bet authority.

This consumer never changes a forecast, recomputes odds, or writes an execution
ledger. Questionable/doubtful players donate zero vacancy minutes in V1; their
confirmation is an availability-gate observation, not evidence for a minutes bump.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

from final_availability import norm

MAX_CAPTURE_AGE_MINUTES = 20
MAX_BASELINE_AGE_MINUTES = 120
BLOCKED = {"QUESTIONABLE", "DOUBTFUL"}


def stamp(value):
    t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("Offset required")
    return t.astimezone(timezone.utc)


def game_key(home, away, tip):
    return norm(home), norm(away), stamp(tip)


def analyze(prediction, audit, now=None):
    """Strict same-slate/game/team/player match; report only changed gate candidates."""
    now = now or datetime.now(timezone.utc)
    report = {"date": prediction.get("date"), "policy": "SHADOW_ONLY_NO_BET_AUTHORITY",
              "generated_at_utc": now.isoformat(), "forecast_generated_at": prediction.get("generated"),
              "status": "UNVERIFIED", "games": [], "candidates": 0}
    try:
        generated = stamp(prediction["generated"])
        if (prediction["date"] != audit["date"] or generated > now
                or not prediction.get("injury_feed", {}).get("healthy")):
            return report
    except (KeyError, TypeError, ValueError):
        return report
    audit_games = {}
    for g in audit.get("games", []):
        try:
            key = game_key(g["teams"]["home"]["name"], g["teams"]["away"]["name"], g["tip"])
        except (KeyError, ValueError, TypeError):
            continue
        audit_games.setdefault(key, []).append(g)
    for g in prediction.get("games", []):
        try:
            key = game_key(g["home"]["name"], g["away"]["name"], g["tip"])
            matches = audit_games.get(key, [])
        except (KeyError, ValueError, TypeError):
            continue
        entry = {"game": g["away"]["name"] + " @ " + g["home"]["name"], "tip": g["tip"],
                 "status": "NO_UNIQUE_AUDIT", "players": []}
        report["games"].append(entry)
        if len(matches) != 1:
            continue
        a = matches[0]
        try:
            checked = stamp(a["checked_at_utc"])
            baseline = stamp(a["baseline_checked_at_utc"])
            minutes = (key[2] - checked).total_seconds() / 60
            baseline_age = (checked - baseline).total_seconds() / 60
            if not (generated <= checked <= now and 0 < minutes <= MAX_CAPTURE_AGE_MINUTES
                    and 0 <= baseline_age <= MAX_BASELINE_AGE_MINUTES
                    and baseline >= generated - timedelta(minutes=10)):
                entry["status"] = "INVALID_OR_STALE_CAPTURE"
                continue
        except (KeyError, ValueError, TypeError):
            entry["status"] = "INVALID_OR_STALE_CAPTURE"
            continue
        if a.get("source_errors") or audit.get("errors"):
            entry["status"] = "SOURCE_ERROR"
            continue
        entry["checked_at_utc"] = checked.isoformat()
        entry["minutes_to_tip_at_capture"] = round(minutes, 2)
        entry["status"] = "REVIEWED"
        entry["timing"] = "PRETIP" if now < key[2] else "RETROSPECTIVE"
        for p in g.get("props", []):
            old = p.get("injury_status")
            if old not in BLOCKED:
                continue
            name = norm(p.get("player"))
            team = norm(p.get("team"))
            if not name or team not in key[:2]:
                continue
            peers = [q for q in g.get("props", []) if norm(q.get("player")) == name]
            t = a["teams"]["home" if team == key[0] else "away"]
            starters = t.get("lineup", {})
            lineup_players = starters.get("players", [])
            ids = [str(x.get("player_id") or "") for x in lineup_players]
            names = [norm(x.get("name")) for x in lineup_players]
            if (len(peers) != 1 or t.get("injury_status") != "REPORTED"
                    or starters.get("status") != "CONFIRMED" or len(lineup_players) != 5
                    or len(set(ids)) != 5 or "" in ids or len(set(names)) != 5 or "" in names
                    or not all(x.get("status") == "CONFIRMED" for x in lineup_players)):
                continue
            candidates = [x for x in t.get("starter_reconciliation", []) if norm(x.get("name")) == name]
            if len(candidates) != 1:
                continue
            c = candidates[0]
            if (c.get("advisory_status") != "AVAILABLE_CONFIRMED_STARTER_REVIEW"
                    or c.get("baseline_status") != old or c.get("reported_status") == "OUT"
                    or c.get("source") != "NBA_CONFIRMED_STARTING_FIVE"
                    or c.get("model_override") is not False
                    or name not in names or str(c.get("nba_player_id")) != ids[names.index(name)]):
                continue
            markets = []
            for stat, m in p.get("props", {}).items():
                if (m.get("availability_block") is True and m.get("block_reason") == "PLAYER_AVAILABILITY"
                        and m.get("line") is not None and m.get("odds") is not None):
                    markets.append({"stat": stat, "projection": m.get("pred"),
                                    "prior_line": m["line"], "prior_odds": m["odds"],
                                    "prior_book": m.get("book"),
                                    "price_status": "PRIOR_QUOTE_NOT_REVALIDATED",
                                    "eligible": False})
            entry["players"].append({"player": p["player"], "team": p["team"],
                                     "nba_player_id": c["nba_player_id"], "original_status": old,
                                     "shadow_status": "CONFIRMED_STARTER_GATE_REVIEW",
                                     "prior_projected_minutes": p.get("proj_min"),
                                     "projection_policy": "UNCHANGED_NO_ASSUMED_VACANCY",
                                     "minutes_restriction_verified": False,
                                     "markets": markets, "model_override": False})
            report["candidates"] += len(markets)
    if any(g["status"] == "REVIEWED" for g in report["games"]):
        report["status"] = "SHADOW_REVIEW"
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--prediction", required=True, type=Path)
    parser.add_argument("--audit", required=True, type=Path)
    args = parser.parse_args()
    report = analyze(json.loads(args.prediction.read_text()), json.loads(args.audit.read_text()))
    # Print only. Never write canonical model or historical evidence paths.
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
