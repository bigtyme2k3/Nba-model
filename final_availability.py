"""Independent final availability audit. No odds calls or prediction writes."""
from __future__ import annotations

import argparse
import csv
import html
import json
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from active_slate_date import resolve_target_date, in_season

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
NBA = "https://stats.nba.com/js/data/leaders/00_daily_lineups_{}.json"
ROOT = Path("data/tracking/final_availability")
PUBLIC = Path("docs/final-check")
ALIASES = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS",
           "UTAH": "UTA", "WSH": "WAS", "BRK": "BKN", "PHO": "PHX"}
BLOCKING = {"OUT", "DOUBTFUL", "QUESTIONABLE"}


def utcnow():
    return datetime.now(timezone.utc)


def stamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def code(value):
    value = str(value or "").upper()
    return ALIASES.get(value, value)


def norm(value):
    return "".join(c for c in unicodedata.normalize("NFKD", str(value or "").casefold())
                   if c.isalnum())


def get_json(url):
    req = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json",
                                "Referer": "https://www.nba.com/"})
    with urlopen(req, timeout=12) as response:
        return json.load(response)


def eligible_games(payload, now, minimum=5, maximum=20):
    result = []
    for event in payload.get("events", []):
        try:
            comp = event["competitions"][0]
            status = (comp.get("status") or event.get("status") or {}).get("type", {})
            if status.get("state") != "pre":
                continue
            if status.get("name") not in (None, "STATUS_SCHEDULED", "STATUS_PRE_GAME"):
                continue
            tip = stamp(event["date"])
            mins = (tip - now).total_seconds() / 60
            if not minimum <= mins <= maximum:
                continue
            teams = {c["homeAway"]: {"id": str(c["team"]["id"]),
                                     "code": code(c["team"]["abbreviation"]),
                                     "name": c["team"]["displayName"]}
                     for c in comp["competitors"]}
            if set(teams) != {"home", "away"} or not all(t["code"] for t in teams.values()):
                continue
            result.append({"event_id": str(event["id"]), "tip": event["date"], "teams": teams})
        except (KeyError, IndexError, ValueError, TypeError):
            continue
    return result


def severity(value):
    if isinstance(value, dict):
        value = value.get("name") or value.get("description") or value.get("type")
    value = str(value or "").strip().lower()
    return {"out": "OUT", "doubtful": "DOUBTFUL", "questionable": "QUESTIONABLE",
            "probable": "PROBABLE", "day-to-day": "QUESTIONABLE", "day to day": "QUESTIONABLE",
            "ir": "OUT", "suspended": "OUT", "available": "AVAILABLE",
            "active": "AVAILABLE"}.get(value, "UNKNOWN")


def injury_row(item):
    """Retain named status observations, including unknown statuses for review."""
    if not isinstance(item, dict):
        return None
    athlete = item.get("athlete") or {}
    if not isinstance(athlete, dict):
        return None
    name = athlete.get("displayName") or athlete.get("fullName")
    if not isinstance(name, str) or not norm(name):
        return None
    return {"name": name, "player_id": str(athlete.get("id") or ""),
            "status": severity(item.get("status") or item.get("type"))}


def item_team_ids(item):
    """Only explicit team IDs are meaningful; never infer identity from URL/name."""
    if not isinstance(item, dict):
        return set()
    athlete = item.get("athlete")
    values = [item.get("team")]
    if isinstance(athlete, dict):
        values.append(athlete.get("team"))
    return {str(t["id"]) for t in values if isinstance(t, dict) and t.get("id")}


def injury_group(items, source, team_id=None):
    rows = [injury_row(item) if not (team_id and item_team_ids(item) - {team_id})
            else None for item in items]
    named = [r for r in rows if r is not None]
    names = [norm(r["name"]) for r in named]
    ids = [r["player_id"] for r in named if r["player_id"]]
    valid = (bool(named) and len(named) == len(items)
             and all(r["status"] != "UNKNOWN" for r in named)
             and len(names) == len(set(names)) and len(ids) == len(set(ids)))
    quality = "POSITIVE" if valid else "EMPTY" if not items else "INVALID_OR_CONFLICTING_ROWS"
    return {"verified": valid, "rows": named, "source": source, "quality": quality,
            "input_rows": len(items), "rejected_rows": len(items) - len(named)}


def injury_groups(payload):
    """Only an explicit ESPN team group establishes team report coverage."""
    groups = {}
    if not isinstance(payload, dict) or not isinstance(payload.get("injuries"), list):
        return groups
    for group in payload["injuries"]:
        if not isinstance(group, dict):
            continue
        team = group.get("team") or {}
        team_id = str(team.get("id") or "") if isinstance(team, dict) else ""
        items = group.get("injuries")
        if not team_id:
            continue
        if not isinstance(items, list):
            # An identified flat injury item is not an explicit team report.
            if injury_row(group):
                continue
            parsed = {"verified": False, "rows": [], "source": "ESPN_LEAGUE_TEAM_GROUP",
                      "quality": "MALFORMED_GROUP", "input_rows": 0, "rejected_rows": 0}
        else:
            parsed = injury_group(items, "ESPN_LEAGUE_TEAM_GROUP", team_id)
        if team_id in groups:
            groups[team_id]["verified"] = False
            groups[team_id]["quality"] = "DUPLICATE_GROUP"
            groups[team_id]["rows"].extend(parsed["rows"])
            groups[team_id]["input_rows"] += parsed["input_rows"]
            groups[team_id]["rejected_rows"] += parsed["rejected_rows"]
        else:
            groups[team_id] = parsed
    return groups


def unassigned_injury_rows(payload):
    """Flat and unscoped groups may contain evidence but not team coverage."""
    rows = []
    if not isinstance(payload, dict) or not isinstance(payload.get("injuries"), list):
        return rows
    for group in payload["injuries"]:
        if not isinstance(group, dict):
            continue
        team = group.get("team") or {}
        team_id = str(team.get("id") or "") if isinstance(team, dict) else ""
        items = group.get("injuries")
        if isinstance(items, list) and team_id:
            continue  # explicit group handled above
        for item in items if isinstance(items, list) else [group]:
            row = injury_row(item)
            if row:
                explicit_ids = item_team_ids(item)
                if explicit_ids:
                    row["observed_team_ids"] = sorted(explicit_ids)
                rows.append(row)
    return rows


def classify_team_payload(payload, team_id):
    """Classify a team response, without inferring completeness from HTTP success."""
    if not isinstance(payload, dict) or not isinstance(payload.get("injuries"), list):
        return None, "MALFORMED_RESPONSE"
    outer_team = payload.get("team")
    if outer_team is not None and not isinstance(outer_team, dict):
        return None, "MALFORMED_RESPONSE"
    outer_id = str((outer_team or {}).get("id") or "")
    if outer_id and outer_id != team_id:
        return None, "TEAM_ID_MISMATCH"
    items = payload["injuries"]
    groups = injury_groups(payload)
    if groups:
        if set(groups) != {team_id}:
            return None, "TEAM_ID_MISMATCH"
        # Do not silently discard flat rows or additional ambiguous groups.
        if len(items) != 1 or not isinstance(items[0], dict) or not isinstance(items[0].get("injuries"), list):
            return None, "AMBIGUOUS_GROUP_SHAPE"
        result = {**groups[team_id], "source": "ESPN_TEAM_ENDPOINT_GROUP"}
    else:
        if outer_id != team_id:
            return None, "MISSING_TEAM_ID"
        result = injury_group(items, "ESPN_TEAM_ENDPOINT", team_id)
    return (result if result["rows"] else None), result["quality"]


def team_injury_group(payload, team_id):
    return classify_team_payload(payload, team_id)[0]


def fetch_team_injury_attempt(team_id):
    """Record receipt and typed failure, never claim freshness of the upstream report."""
    try:
        payload = get_json(ESPN + "/teams/" + team_id + "/injuries")
        received = utcnow().isoformat()
        group, result = classify_team_payload(payload, team_id)
        return group, {"result": result, "received_at_utc": received,
                       "named_rows": len(group["rows"]) if group else 0}
    except HTTPError as exc:
        return None, {"result": "HTTP_ERROR", "http_status": exc.code,
                      "received_at_utc": utcnow().isoformat(), "named_rows": 0}
    except OSError:
        return None, {"result": "TRANSPORT_ERROR", "received_at_utc": utcnow().isoformat(),
                      "named_rows": 0}
    except (ValueError, TypeError, KeyError):
        return None, {"result": "DECODE_OR_SCHEMA_ERROR", "received_at_utc": utcnow().isoformat(),
                      "named_rows": 0}


def fetch_team_injuries(team_id):
    """Compatibility helper for callers interested only in the parsed group."""
    return fetch_team_injury_attempt(team_id)[0]


def roster_name_index(feed, games):
    """Use exact official slate roster names only, not prior box-score membership.

    NBA and ESPN IDs are different namespaces. A name-only match is explicitly
    unverified and cannot establish complete injury coverage or clear a player.
    """
    teams = {}
    pairs = set()
    for game in games:
        h, a = game["teams"]["home"], game["teams"]["away"]
        pairs.add((h["code"], a["code"]))
        for t in (h, a):
            teams.setdefault(t["code"], set()).add(t["id"])
    roster = {}
    ids = {}
    if not isinstance(feed, dict) or not isinstance(feed.get("games"), list):
        return {}
    def matchup(game):
        if not isinstance(game, dict):
            return None
        home, away = game.get("homeTeam") or {}, game.get("awayTeam") or {}
        if not isinstance(home, dict) or not isinstance(away, dict):
            return None
        return code(home.get("teamAbbreviation")), code(away.get("teamAbbreviation"))

    matchups = [matchup(game) for game in feed["games"]]
    for game, pair in zip(feed["games"], matchups):
        if pair is None:
            continue
        for side in ("home", "away"):
            t = game.get(side + "Team") or {}
            if not isinstance(t, dict):
                continue
            team_code = code(t.get("teamAbbreviation"))
            players = t.get("players")
            if not team_code or not isinstance(players, list):
                continue
            for p in players:
                if not isinstance(p, dict):
                    continue
                name = p.get("playerName") or (
                    str(p.get("firstName") or "") + " " + str(p.get("lastName") or "")).strip()
                pid = str(p.get("personId") or "")
                if norm(name) and pid:
                    roster.setdefault(norm(name), []).append((team_code, pid, pair))
                    ids.setdefault(pid, []).append((team_code, norm(name)))
    return {name: (next(iter(teams[entries[0][0]])), entries[0][1])
            for name, entries in roster.items() if len(entries) == 1
            and entries[0][0] in teams and len(teams[entries[0][0]]) == 1
            and entries[0][2] in pairs and matchups.count(entries[0][2]) == 1
            and len(ids[entries[0][1]]) == 1}


def collect_injury_evidence(payload, feed, games):
    """Recover positive scoped rows, keeping a diagnostic for each eligible team."""
    groups = injury_groups(payload)
    team_ids = {t["id"] for g in games for t in g["teams"].values()}
    diagnostics = {tid: {"league_result": groups.get(tid, {}).get("quality", "MISSING_GROUP"),
                         "fallback": None} for tid in sorted(team_ids)}
    # Empty is unknown. Try recovery for missing/empty groups only; never silently
    # replace an explicit malformed or contradictory group with a different report.
    missing = [tid for tid in sorted(team_ids) if tid not in groups or groups[tid]["quality"] == "EMPTY"]
    if missing:
        with ThreadPoolExecutor(max_workers=min(4, len(missing))) as pool:
            for tid, (result, attempt) in zip(missing, pool.map(fetch_team_injury_attempt, missing)):
                diagnostics[tid]["fallback"] = attempt
                if result is not None:
                    groups[tid] = result
    unassigned = unassigned_injury_rows(payload)
    roster = roster_name_index(feed, games)
    counts = {}
    id_counts = {}
    for r in unassigned:
        key = norm(r["name"])
        counts[key] = counts.get(key, 0) + 1
        if r["player_id"]:
            id_counts[r["player_id"]] = id_counts.get(r["player_id"], 0) + 1
    unresolved = []
    matched = 0
    for r in unassigned:
        key = norm(r["name"])
        scoped_conflict = (key in roster and bool(set(r.get("observed_team_ids", [])) - {roster[key][0]}))
        if (counts[key] != 1 or key not in roster or r["status"] == "UNKNOWN" or scoped_conflict
                or id_counts.get(r["player_id"], 0) > 1):
            unresolved.append(r)
            # If a conflicting unscoped row's name already occurs in an explicit
            # team report, do not leave that report certified merely because the
            # row could not be uniquely assigned. This is a downgrade, not a join.
            for tid in team_ids:
                group = groups.get(tid)
                if group and any(norm(x["name"]) == key for x in group["rows"]):
                    group["verified"] = False
                    group["quality"] = "UNRESOLVED_NAME_CONFLICT"
            if key in roster and not scoped_conflict:
                tid, nba_id = roster[key]
                group = groups.setdefault(tid, {"verified": False, "rows": [],
                    "source": "ESPN_LEAGUE_ROSTER_NAME_MATCH", "quality": "ADVISORY_ONLY"})
                group["verified"] = False
                group["quality"] = "UNRESOLVED_NAME_CONFLICT"
                # Preserve the contradiction for starter reconciliation; never clear.
                group["rows"].append({**r, "identity_basis": "NBA_ROSTER_NAME_MATCH_UNVERIFIED",
                                      "nba_player_id": nba_id})
            continue
        team_id, nba_id = roster[key]
        group = groups.setdefault(team_id, {"verified": False, "rows": [],
                                            "source": "ESPN_LEAGUE_ROSTER_NAME_MATCH", "quality": "ADVISORY_ONLY"})
        existing = [x for x in group["rows"] if norm(x["name"]) == key]
        if (len(existing) == 1 and existing[0]["status"] == r["status"]
                and (not existing[0]["player_id"] or not r["player_id"]
                     or existing[0]["player_id"] == r["player_id"])):
            matched += 1
            continue
        group["verified"] = False
        group["quality"] = "ADVISORY_ONLY" if not existing else "UNRESOLVED_NAME_CONFLICT"
        group["rows"].append({**r, "identity_basis": "NBA_ROSTER_NAME_MATCH_UNVERIFIED",
                              "nba_player_id": nba_id})
        matched += 1
    for tid, diagnostic in diagnostics.items():
        group = groups.get(tid, {})
        diagnostic.update({"final_result": group.get("quality", "NO_REPORT"),
                           "reported": bool(group.get("verified")), "source": group.get("source"),
                           "named_rows": len(group.get("rows", []))})
    summary = {"schema_version": 2,
               "explicit_team_reports": sum(g["verified"] for tid, g in groups.items() if tid in team_ids),
               "eligible_teams": len(team_ids), "unassigned_league_rows": len(unassigned),
               "advisory_roster_matches": matched, "unresolved_rows": len(unresolved),
               "fallback_teams_checked": len(missing), "teams": diagnostics}
    return groups, summary, unresolved


def nba_lineups(payload, home, away):
    """Only a unique game match and five explicit confirmed players per team qualify."""
    matches = [g for g in payload.get("games", [])
               if code((g.get("homeTeam") or {}).get("teamAbbreviation")) == home
               and code((g.get("awayTeam") or {}).get("teamAbbreviation")) == away]
    result = {}
    for side in ("home", "away"):
        players = []
        if len(matches) == 1:
            for p in (matches[0].get(side + "Team") or {}).get("players", []):
                if not p.get("position") or p.get("rosterStatus") != "Active":
                    continue
                name = p.get("playerName") or (
                    str(p.get("firstName") or "") + " " + str(p.get("lastName") or "")).strip()
                players.append({"name": name, "player_id": str(p.get("personId") or ""),
                                "position": p["position"],
                                "status": str(p.get("lineupStatus") or "").strip().upper()})
        complete = (len(players) == 5 and all(p["name"] and p["player_id"] for p in players)
                    and len({p["player_id"] for p in players}) == 5
                    and len({norm(p["name"]) for p in players}) == 5)
        confirmed = complete and all(p["status"] == "CONFIRMED" for p in players)
        result[side] = {"status": "CONFIRMED" if confirmed else
                        "EXPECTED_OR_PARTIAL" if players else "UNAVAILABLE",
                        "players": players}
    return result


def read_baseline(target, raw=Path("data/raw")):
    """Reference only; missing or stale reports do not establish a status change."""
    try:
        meta = json.loads((raw / "injuries_status.json").read_text())
        if meta.get("target_date") != target or meta.get("status") != "ok":
            return {}, None
        captured = meta.get("completed_at_utc") or meta.get("generated_at_utc")
        age = (utcnow() - stamp(captured)).total_seconds()
        if not 0 <= age <= 18 * 3600:
            return {}, None
        with (raw / ("injuries_" + target + ".csv")).open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        if not rows or any(r.get("game_date") != target for r in rows):
            return {}, None
        grouped = {}
        for r in rows:
            key = (norm(r["team"]), norm(r["player"]))
            if key[1]:
                grouped.setdefault(key, []).append(r["severity"])
        return {k: v[0] if len(v) == 1 else "AMBIGUOUS" for k, v in grouped.items()}, captured
    except (OSError, ValueError, TypeError, KeyError):
        return {}, None


def reconcile_starters(starters, injuries, baseline, team, group_verified=False):
    """Confirmed lineup is positive evidence, never an automatic model override.

    OUT conflicts and duplicate names remain unresolved. ESPN league rows can have
    no team: use a blank-team baseline only when the name is unique in the report
    and the official confirmed starting five supplies team identity.
    """
    if starters.get("status") != "CONFIRMED":
        return []
    result = []
    for p in starters["players"]:
        name = norm(p["name"])
        matches = [r for r in injuries if norm(r["name"]) == name]
        reported = matches[0]["status"] if len(matches) == 1 else None
        if (reported == "AVAILABLE" and (not group_verified or
                matches[0].get("identity_basis") == "NBA_ROSTER_NAME_MATCH_UNVERIFIED")):
            reported = None  # never clear an earlier OUT from a name-only report
        before = baseline.get((norm(team["name"]), name))
        keys = [k for k in baseline if k[1] == name]
        if before is None and keys == [("", name)]:
            before = baseline[keys[0]]
        if len(matches) > 1 or len(keys) > 1 or before == "AMBIGUOUS":
            effective = "UNRESOLVED_DUPLICATE"
        elif reported == "OUT" or (before == "OUT" and reported != "AVAILABLE"):
            effective = "UNRESOLVED_OUT_CONFLICT"
        elif reported in {"QUESTIONABLE", "DOUBTFUL"} or before in {"QUESTIONABLE", "DOUBTFUL"}:
            effective = "AVAILABLE_CONFIRMED_STARTER_REVIEW"
        else:
            effective = "CONFIRMED_STARTER"
        result.append({"name": p["name"], "nba_player_id": p["player_id"],
                       "reported_status": reported, "baseline_status": before,
                       "advisory_status": effective,
                       "source": "NBA_CONFIRMED_STARTING_FIVE",
                       "model_override": False})
    return result


def audit_game(game, groups, lineup, baseline, baseline_time, checked):
    minutes = (stamp(game["tip"]) - checked).total_seconds() / 60
    if minutes <= 0:
        return None
    teams = {}
    for side, team in game["teams"].items():
        group = groups.get(team["id"], {"verified": False, "rows": []})
        injuries = group["rows"]
        prior = {name: status for (t, name), status in baseline.items() if t == norm(team["name"])}
        current = {norm(p["name"]): p for p in injuries}
        changes = []
        if baseline_time and group["verified"]:
            for p in injuries:
                old = prior.get(norm(p["name"]), "NOT_LISTED")
                if old != p["status"]:
                    changes.append({"name": p["name"], "before": old, "now": p["status"]})
            for name, old in prior.items():
                if name not in current:
                    changes.append({"name": name, "before": old, "now": "NOT_LISTED_UNVERIFIED"})
        starters = lineup[side]
        conflicts = [p["name"] for p in starters["players"] if any(
            norm(r["name"]) == norm(p["name"]) and r["status"] in BLOCKING for r in injuries)]
        teams[side] = {**team, "injury_status": "REPORTED" if group["verified"] else "UNVERIFIED",
                       "injuries": injuries, "injury_source": group.get("source"),
                       "changes": changes, "lineup": starters,
                       "starter_injury_conflicts": conflicts,
                       "starter_reconciliation": reconcile_starters(starters, injuries, baseline, team, group["verified"])}
    warnings = []
    for t in teams.values():
        if t["injury_status"] != "REPORTED":
            warnings.append(t["code"] + " injury coverage unverified")
        if t["lineup"]["status"] != "CONFIRMED":
            warnings.append(t["code"] + " starting five not confirmed")
        if t["starter_injury_conflicts"]:
            warnings.append(t["code"] + " starter/injury conflict")
        if any(p["advisory_status"] != "CONFIRMED_STARTER" for p in t["starter_reconciliation"]):
            warnings.append(t["code"] + " confirmed starter reconciliation requires review")
        if t["changes"]:
            warnings.append(t["code"] + " injury changes require review")
        if any(p["status"] in {"QUESTIONABLE", "DOUBTFUL", "UNKNOWN"} for p in t["injuries"]):
            warnings.append(t["code"] + " unresolved availability")
    if not baseline_time:
        warnings.append("No valid earlier injury report for comparison")
    return {**game, "teams": teams, "checked_at_utc": checked.isoformat(),
            "minutes_to_tip": round(minutes, 2), "target_window": 10 <= minutes <= 15,
            "baseline_checked_at_utc": baseline_time, "warnings": warnings,
            "status": "REVIEW_REQUIRED" if warnings else "NO_FLAGS_REPORTED",
            "policy": "ADVISORY_ONLY_NO_BET_AUTHORITY"}


def capture(target, minimum=5, maximum=20, tip_filter=None):
    if target != resolve_target_date() or not in_season(target):
        return None
    board_url = ESPN + "/scoreboard?dates=" + target.replace("-", "") + "&limit=30"
    board = get_json(board_url)
    started = utcnow()
    games = eligible_games(board, started, minimum, maximum)
    if tip_filter is not None:
        wanted = stamp(tip_filter)
        if wanted.tzinfo is None:
            raise ValueError("Tip filter requires timezone")
        games = [g for g in games if stamp(g["tip"]) == wanted]
    if not games:
        return None
    errors = {}
    try:
        injury_payload = get_json(ESPN + "/injuries")
    except Exception as exc:
        injury_payload = {}
        errors["injuries"] = str(exc)
    league_received = utcnow()
    try:
        feed = get_json(NBA.format(target.replace("-", "")))
        if not isinstance(feed.get("games"), list):
            raise ValueError("Unrecognized NBA lineup feed")
    except Exception as exc:
        feed = {}
        errors["lineups"] = str(exc)
    lineups_received = utcnow()
    groups, injury_summary, unresolved = collect_injury_evidence(injury_payload, feed, games)
    if not injury_summary["explicit_team_reports"] and "injuries" not in errors:
        errors["injuries"] = "No verified injury team reports; name-only matches are advisory"
    baseline, baseline_time = read_baseline(target)
    # Recheck schedule and pregame status after the slower injury/lineup requests.
    # Never publish a completed check outside the configured capture window.
    final_board = get_json(board_url)
    checked = utcnow()
    if not started <= league_received <= lineups_received <= checked:
        return None
    for diagnostic in injury_summary["teams"].values():
        attempt = diagnostic.get("fallback")
        if attempt:
            try:
                receipt = stamp(attempt["received_at_utc"])
                if not lineups_received <= receipt <= checked:
                    return None
            except (KeyError, TypeError, ValueError):
                return None
    initial = {(g["event_id"], stamp(g["tip"]), g["teams"]["home"]["id"],
                g["teams"]["away"]["id"]) for g in games}
    final_games = eligible_games(final_board, checked, minimum, maximum)
    rows = []
    for game in final_games:
        identity = (game["event_id"], stamp(game["tip"]), game["teams"]["home"]["id"],
                    game["teams"]["away"]["id"])
        if identity not in initial:
            continue
        lineup = nba_lineups(feed, game["teams"]["home"]["code"], game["teams"]["away"]["code"])
        row = audit_game(game, groups, lineup, baseline, baseline_time, checked)
        if row:
            rows.append(row)
    if not rows:
        return None
    payload = {"date": target, "checked_at_utc": checked.isoformat(),
               "source_receipts": {"initial_scoreboard_at_utc": started.isoformat(),
                                   "league_attempt_completed_at_utc": league_received.isoformat(),
                                   "lineups_attempt_completed_at_utc": lineups_received.isoformat(),
                                   "final_scoreboard_at_utc": checked.isoformat()},
               "sources": {"injuries": ESPN + "/injuries",
                           "team_injuries": ESPN + "/teams/{team_id}/injuries",
                           "lineups": NBA.format(target.replace("-", ""))},
               "errors": errors, "injury_evidence": injury_summary,
               "unresolved_injury_rows": unresolved, "games": rows}
    return payload


def save_snapshot(payload, root=ROOT):
    folder = root / payload["date"]
    folder.mkdir(parents=True, exist_ok=True)
    filename = stamp(payload["checked_at_utc"]).strftime("%Y%m%dT%H%M%S%fZ") + ".json"
    path = folder / filename
    with path.open("x", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return path


def latest_games(target, root=ROOT):
    games = {}
    for path in sorted((root / target).glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("date") != target:
            continue
        for row in payload["games"]:
            key = row["event_id"]
            if key not in games or stamp(row["checked_at_utc"]) > stamp(games[key]["checked_at_utc"]):
                games[key] = {**row, "source_errors": payload.get("errors", {}),
                              "injury_evidence": payload.get("injury_evidence")}
    return sorted(games.values(), key=lambda g: g["tip"])


def publish(target, root=ROOT, public=PUBLIC):
    """A small independently published report; never rewrites model forecasts."""
    games = latest_games(target, root)
    public.mkdir(parents=True, exist_ok=True)
    e = lambda value: html.escape(str(value))
    cards = []
    for g in games:
        teams = []
        for side in ("away", "home"):
            t = g["teams"][side]
            starters = ", ".join(p["name"] + " (" + p["status"] + ")" for p in t["lineup"]["players"])
            injuries = ", ".join(p["name"] + ": " + p["status"] +
                             (" (name match; unverified)" if p.get("identity_basis") else "")
                             for p in t["injuries"])
            changes = "; ".join(p["name"] + ": " + p["before"] + " → " + p["now"] for p in t["changes"])
            reconciled = "; ".join(p["name"] + ": " + p["advisory_status"] for p in t.get("starter_reconciliation", [])
                                   if p["advisory_status"] != "CONFIRMED_STARTER")
            teams.append("<h3>" + e(t["name"]) + "</h3><p>Lineup: <b>" + e(t["lineup"]["status"])
                         + "</b> — " + e(starters or "Not published") + "</p><p>Injuries: "
                         + e(t["injury_status"]) + " — " + e(injuries or "No entries returned; not proof of availability")
                         + "</p><p>Changes: " + e(changes or "None detected (or no comparison)")
                         + "</p><p>Confirmed starter reconciliation (advisory only): "
                         + e(reconciled or "No conflicting confirmed starters recorded") + "</p>")
        cards.append("<section><h2>" + e(g["teams"]["away"]["code"] + " @ " + g["teams"]["home"]["code"])
                     + "</h2><p><b>" + e(g["status"]) + "</b> · " + e(g["minutes_to_tip"])
                     + " min before scheduled tip · " + e(g["checked_at_utc"]) + " UTC</p><p>"
                     + e("; ".join(g["warnings"]) or "No flags reported; not a clearance")
                     + "</p><p>" + e("; ".join(k + ": " + v for k, v in g["source_errors"].items()))
                     + "</p>" + "".join(teams) + "</section>")
    page = ("<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' "
            "content='width=device-width,initial-scale=1'><title>NBA final availability check</title>"
            "<style>body{font:16px system-ui;background:#091017;color:#e7edf4;max-width:850px;"
            "margin:auto;padding:20px}section{border:1px solid #455260;padding:16px;margin:16px 0;"
            "border-radius:12px}a{color:#8bcaff}h1,h2,h3{line-height:1.2}p{line-height:1.5}</style>"
            "<a href='../index.html'>Back to NBA model</a><h1>Final injury &amp; lineup check</h1>"
            "<p>Eastern slate date: <b>" + e(target) + "</b></p>"
            "<p>Advisory only. Historical captures are not current availability. No odds, predictions, "
            "or calibration changed. Missing/expected starters are not confirmed; verify late changes.</p>"
            "<p>Only games with a completed pre-tip check appear below. Other games are not checked.</p>"
            + ("".join(cards) or "<p>No completed checks for this slate.</p>") + "</html>")
    (public / (target + ".html")).write_text(page, encoding="utf-8")
    (public / (target + ".json")).write_text(json.dumps({"date": target, "games": games},
                                                       ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["capture", "publish"])
    parser.add_argument("--date", default="")
    parser.add_argument("--tip", default=None, help="Optional exact scheduled tip timestamp for a follow-up group")
    args = parser.parse_args()
    target = resolve_target_date(args.date)
    if args.mode == "publish":
        publish(target)
    else:
        payload = capture(target, tip_filter=args.tip)
        if payload:
            print(save_snapshot(payload))
        else:
            print("No eligible completed pre-tip checks")


if __name__ == "__main__":
    main()
