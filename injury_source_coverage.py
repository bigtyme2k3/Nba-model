"""Read-only measurement of archived final-check injury source reliability.

Reports capture coverage, receipt diagnostics, and positive scoped report evidence.
Never certifies roster completeness, rewrites archives, or calls any source.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from minutes_calibration import norm, stamp

ET = ZoneInfo("America/New_York")
SCOPED = {"ESPN_LEAGUE_TEAM_GROUP", "ESPN_TEAM_ENDPOINT", "ESPN_TEAM_ENDPOINT_GROUP"}
STATUSES = {"OUT", "DOUBTFUL", "QUESTIONABLE", "PROBABLE", "AVAILABLE"}


def load(path):
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


def game_pair(game):
    teams = game.get("teams", {})
    if not isinstance(teams, dict):
        return None
    a, h = (teams.get(k, {}) for k in ("away", "home"))
    if not isinstance(a, dict) or not isinstance(h, dict):
        return None
    names = norm(a.get("name")), norm(h.get("name"))
    ids = str(a.get("id") or ""), str(h.get("id") or "")
    if not all((*names, *ids)) or names[0] == names[1] or ids[0] == ids[1]:
        return None
    return names, ids


def latest_captures(root, day):
    groups = defaultdict(list)
    bad = 0
    for path in sorted((root / "data/tracking/final_availability" / str(day)).glob("*.json")):
        payload = load(path)
        checked = stamp(payload.get("checked_at_utc"))
        games = payload.get("games")
        if payload.get("date") != str(day) or checked is None or not isinstance(games, list):
            bad += 1
            continue
        for game in games:
            if not isinstance(game, dict):
                bad += 1
                continue
            tip, pair, event = stamp(game.get("tip")), game_pair(game), str(game.get("event_id") or "")
            if (not tip or tip.astimezone(ET).date() != day or not pair or not event
                    or stamp(game.get("checked_at_utc")) != checked
                    or not 5 <= (tip-checked).total_seconds()/60 <= 20):
                bad += 1
                continue
            groups[event].append((checked, tip, pair, game, payload))
    latest = []
    for entries in groups.values():
        if len({(e[1],e[2]) for e in entries}) != 1:
            bad += len(entries)
            continue
        when = max(e[0] for e in entries)
        ties = [e for e in entries if e[0] == when]
        if any(e[3:] != ties[0][3:] for e in ties):
            bad += len(ties)
            continue
        latest.append(ties[0])
    # A pair must not map to two different ESPN events during the same slate.
    counts = Counter(e[2][0] for e in latest)
    return [e for e in latest if counts[e[2][0]] == 1], bad + sum(counts[e[2][0]] != 1 for e in latest)


def execution_games(root, day):
    schedule = defaultdict(set)
    rows = load(root / f"data/tracking/execution_daily/{day}.json").get("rows", [])
    for row in rows:
        if not isinstance(row, dict):
            continue
        game = tuple(norm(n) for n in str(row.get("game") or "").split(" @ "))
        tip, seen = stamp(row.get("commence_time")), stamp(row.get("execution_generated_at_utc"))
        if (row.get("date") == str(day) and len(game) == 2 and all(game) and game[0] != game[1]
                and row.get("capture_class") == "PRETIP_EXECUTION" and tip and seen and seen < tip
                and tip.astimezone(ET).date() == day):
            schedule[game].add(tip)
    return {p: next(iter(tips)) for p, tips in schedule.items() if len(tips) == 1}


def receipts_valid(payload, checked):
    r = payload.get("source_receipts")
    if not isinstance(r, dict):
        return None
    times = tuple(stamp(r.get(k)) for k in ("initial_scoreboard_at_utc",
                "league_attempt_completed_at_utc", "lineups_attempt_completed_at_utc", "final_scoreboard_at_utc"))
    return times if all(times) and times[0] <= times[1] <= times[2] <= times[3] == checked else None


def team_diagnostic(payload, team, checked):
    """Legacy labels remain historical, not upgraded to independently monitored evidence."""
    summary = payload.get("injury_evidence")
    if not isinstance(summary, dict) or summary.get("schema_version") != 2:
        return "LEGACY_NO_V2_DIAGNOSTICS", None
    teams = summary.get("teams")
    if not isinstance(teams, dict):
        return "INVALID_DIAGNOSTICS", None
    d = teams.get(str(team.get("id") or ""))
    receipts = receipts_valid(payload, checked)
    if not isinstance(d, dict) or not receipts:
        return "INVALID_DIAGNOSTICS", None
    attempt = d.get("fallback")
    reason = None
    if attempt is not None:
        if not isinstance(attempt, dict):
            return "INVALID_DIAGNOSTICS", None
        when = stamp(attempt.get("received_at_utc"))
        reason = attempt.get("result")
        if not when or not receipts[2] <= when <= checked or not isinstance(reason, str):
            return "INVALID_DIAGNOSTICS", None
    reported = team.get("injury_status") == "REPORTED"
    if not isinstance(d.get("reported"), bool) or d["reported"] != reported:
        return "INVALID_DIAGNOSTICS", reason
    if not reported:
        return "UNVERIFIED", reason
    rows, source = team.get("injuries"), team.get("injury_source")
    if (d.get("final_result") != "POSITIVE" or source not in SCOPED or source != d.get("source")
            or not isinstance(rows, list) or not rows or d.get("named_rows") != len(rows)):
        return "INVALID_DIAGNOSTICS", reason
    if source == "ESPN_LEAGUE_TEAM_GROUP":
        if d.get("league_result") != "POSITIVE" or attempt is not None:
            return "INVALID_DIAGNOSTICS", reason
    elif (reason != "POSITIVE" or attempt.get("named_rows") != len(rows)
          or d.get("league_result") not in {"MISSING_GROUP", "EMPTY"}):
        return "INVALID_DIAGNOSTICS", reason
    if any(not isinstance(r, dict) or not norm(r.get("name")) or r.get("status") not in STATUSES
           or r.get("identity_basis") for r in rows):
        return "INVALID_DIAGNOSTICS", reason
    if any(not isinstance(r.get("name"), str) or not isinstance(r.get("player_id", ""), str) for r in rows):
        return "INVALID_DIAGNOSTICS", reason
    names, ids = [norm(r["name"]) for r in rows], [r["player_id"] for r in rows if r.get("player_id")]
    if len(set(names)) != len(names) or len(set(ids)) != len(ids):
        return "INVALID_DIAGNOSTICS", reason
    return "POSITIVE_SCOPED_REPORT", reason


def audit(root, start, end):
    if start > end:
        raise ValueError("start must not exceed end")
    totals, by_team, daily, fallback = Counter(), defaultdict(Counter), {}, Counter()
    for i in range((end-start).days+1):
        day = start + timedelta(days=i)
        schedule = execution_games(root, day)
        captures, bad = latest_captures(root, day)
        local = Counter(execution_games=len(schedule), eligible_final_games=len(captures),
                        rejected_or_ambiguous_capture_rows=bad)
        for checked, tip, pair, game, payload in captures:
            local["final_games_matched_execution"] += int(schedule.get(pair[0]) == tip)
            local["final_games_without_exact_execution_match"] += int(schedule.get(pair[0]) != tip)
            for team in game["teams"].values():
                local["team_captures"] += 1
                local["target_window_team_captures"] += int(10 <= (tip-checked).total_seconds()/60 <= 15)
                archived = "archived_reported" if team.get("injury_status") == "REPORTED" else "archived_unverified"
                local[archived] += 1
                status, reason = team_diagnostic(payload, team, checked)
                local[status] += 1
                code = str(team.get("code") or team.get("id"))
                by_team[code]["team_captures"] += 1
                by_team[code][status] += 1
                by_team[code][archived] += 1
                if reason:
                    fallback[reason] += 1
                    by_team[code]["fallback_" + reason] += 1
        daily[str(day)] = dict(local)
        totals.update(local)
    return {"start": str(start), "end": str(end), "research_only": True,
            "coverage": dict(totals), "fallback_results": dict(fallback),
            "by_team": {k: dict(v) for k,v in sorted(by_team.items())}, "by_date": daily}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    print(json.dumps(audit(args.root,args.start,args.end), indent=2))


if __name__ == "__main__":
    main()
