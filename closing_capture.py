"""Schedule-verified closing prop capture; isolated from forecast collection.

No historical requests. Event discovery is quota-free; a durable main-branch
claim is required before any five-market quote request. Raw provider and ESPN
scheduled tips are retained; the earlier one defines the safe cutoff.
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from active_slate_date import resolve_target_date, in_season
from final_availability import ESPN, get_json
from game_markets import timestamp, number, valid_price
from teams import TEAM_NAMES

MIN = 8
MAX = 25
TARGET = 18
MAX_WAIT = 90
MAX_TIP_DIFFERENCE = 30
POLICY = "ESPN_AND_ODDS_EARLIEST_TIP_V1"
BOOKS = {"draftkings", "fanduel", "fanatics", "novig"}
EXTRA_COLUMNS = ["schedule_event_id", "schedule_commence_time",
                 "provider_commence_time", "schedule_verified_at_utc", "capture_policy"]


def utcnow():
    return datetime.now(timezone.utc)


def minutes(tip, now):
    return (tip - now).total_seconds() / 60


def team(value):
    # Only canonical full names and the explicit Clippers alias, not fuzzy
    # substring matching, are permitted for paid event identity resolution.
    value = str(value or "").strip()
    if value == "Los Angeles Clippers":
        value = "LA Clippers"
    return value if value in TEAM_NAMES else None


def schedule_games(payload, now, target):
    games = []
    for event in payload.get("events", []):
        try:
            comp = event["competitions"][0]
            status = (comp.get("status") or event.get("status") or {}).get("type", {})
            tip = timestamp(event["date"])
            if tip is None or tip.astimezone(ZoneInfo("America/New_York")).date().isoformat() != target:
                continue
            teams = {c["homeAway"]: team(c["team"]["displayName"]) for c in comp["competitors"]}
            if set(teams) != {"home", "away"} or not all(teams.values()) or teams["home"] == teams["away"]:
                continue
            event_id = str(event["id"])
            if not event_id:
                continue
        except (KeyError, TypeError, IndexError, ValueError):
            continue
        pre = status.get("state") == "pre" and status.get("name") in (
            None, "STATUS_SCHEDULED", "STATUS_PRE_GAME")
        mins = minutes(tip, now)
        games.append({"event_id": event_id, "commence_time": tip.isoformat(),
                      "home_team": teams["home"], "away_team": teams["away"],
                      "game": teams["away"] + " @ " + teams["home"],
                      "state": status.get("state"), "status": status.get("name"),
                      "pregame": pre, "minutes_to_tip": round(mins, 3),
                      "eligible": pre and MIN <= mins <= MAX})
    return games


def read_schedule(target):
    return get_json(ESPN + "/scoreboard?dates=" + target.replace("-", "") + "&limit=30")


def selected(games, tip_filter=None):
    wanted = timestamp(tip_filter) if tip_filter else None
    if tip_filter and wanted is None:
        return []
    ids = Counter(g["event_id"] for g in games)
    matchups = Counter((g["home_team"], g["away_team"]) for g in games)
    return [g for g in games if g["eligible"] and ids[g["event_id"]] == 1
            and matchups[(g["home_team"], g["away_team"])] == 1
            and (wanted is None or timestamp(g["commence_time"]) == wanted)]


def wait_for_tip(tip, clock=utcnow, sleep=time.sleep):
    wanted = timestamp(tip)
    if wanted is None:
        return False
    remaining = minutes(wanted, clock())
    if remaining < MIN or remaining > MAX_WAIT + TARGET:
        return False
    if remaining > TARGET:
        sleep((remaining - TARGET) * 60)
    return MIN <= minutes(wanted, clock()) <= MAX


def match_event(game, events, target):
    scheduled = timestamp(game["commence_time"])
    matches = []
    for event in events:
        provider = timestamp(event.get("commence_time"))
        if (provider is None or provider.astimezone(ZoneInfo("America/New_York")).date().isoformat() != target
                or team(event.get("home_team")) != game["home_team"]
                or team(event.get("away_team")) != game["away_team"]
                or abs(minutes(provider, scheduled)) > MAX_TIP_DIFFERENCE
                or not str(event.get("id") or "").strip()):
            continue
        matches.append(event)
    if len(matches) != 1:
        return None
    return matches[0]


def same_provider_event(expected, actual):
    return (str(expected.get("id")) == str(actual.get("id"))
            and team(expected.get("home_team")) == team(actual.get("home_team"))
            and team(expected.get("away_team")) == team(actual.get("away_team"))
            and timestamp(expected.get("commence_time")) == timestamp(actual.get("commence_time")))


def verified_pregame(game, current, checked):
    """Unique unchanged ESPN identity, still pregame, not after cutoff."""
    matching = [g for g in current if g["event_id"] == game["event_id"]]
    return (len(matching) == 1 and matching[0]["pregame"]
            and all(matching[0][k] == game[k] for k in ("commence_time", "home_team", "away_team"))
            and MIN <= minutes(timestamp(game["commence_time"]), checked) <= MAX)


def accepted_rows(rows, game, provider, captured, checked):
    """Only complete, unique, fresh two-sided main prop pairs are admissible."""
    schedule_tip = timestamp(game["commence_time"])
    provider_tip = timestamp(provider["commence_time"])
    cutoff = min(schedule_tip, provider_tip)
    if not (MIN <= minutes(cutoff, captured) <= MAX
            and MIN <= minutes(cutoff, checked) <= MAX):
        return [], {"OUTSIDE_WINDOW": len(rows)}
    groups = defaultdict(list)
    rejects = Counter()
    for row in rows:
        update = timestamp(row.get("last_update"))
        if (not update or not 0 <= (captured - update).total_seconds() <= 1800):
            rejects["STALE_OR_INVALID_MARKET_UPDATE"] += 1
            continue
        if (row.get("book_key") not in BOOKS or not valid_price(row.get("price"))
                or number(row.get("line")) is None or not str(row.get("player") or "").strip()
                or row.get("side") not in {"OVER", "UNDER"}):
            rejects["INVALID_QUOTE"] += 1
            continue
        key = (row["book_key"], row["player"], row["stat"], row["line"])
        groups[key].append(row)
    accepted = []
    for pair in groups.values():
        if len(pair) != 2 or {p["side"] for p in pair} != {"OVER", "UNDER"}:
            rejects["UNPAIRED_OR_AMBIGUOUS_MARKET"] += len(pair)
            continue
        for row in pair:
            accepted.append({**row, "commence_time": cutoff.isoformat(),
                             "scraped_at": captured.isoformat(),
                             "schedule_event_id": game["event_id"],
                             "schedule_commence_time": schedule_tip.isoformat(),
                             "provider_commence_time": provider_tip.isoformat(),
                             "schedule_verified_at_utc": checked.isoformat(),
                             "capture_policy": POLICY})
    return accepted, dict(rejects)


def published_games(path, target):
    """Only previously published strict paired captures suppress another attempt.

    The durable closing claim gate independently prevents cross-run payment.
    """
    ids = set()
    if not path.exists():
        return ids
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                row = json.loads(line)
                if (row.get("game_date") == target and row.get("capture_policy") == POLICY
                        and row.get("schedule_event_id")):
                    ids.add(str(row["schedule_event_id"]))
            except (ValueError, TypeError):
                continue
    return ids


# Receipt statuses recorded only after a paid event-odds request was sent.
PAID_STATUSES = {"CAPTURED", "NO_VALID_PAIRED_QUOTES", "QUOTE_REQUEST_FAILED",
                 "NO_QUOTES_RETURNED", "PROVIDER_EVENT_CHANGED",
                 "SCHEDULE_CHANGED_OR_LATE_AFTER_REQUEST",
                 "SCHEDULE_RECHECK_FAILED_AFTER_REQUEST"}
RECEIPTS = Path("data/tracking/closing_receipts")


def paid_events(receipts, target):
    """Schedule events that already had a paid request on this slate.

    Any published receipt counts, whatever its outcome, so a game is never
    paid for twice even when the first request returned nothing usable.
    """
    ids = set()
    folder = Path(receipts) / target
    if not folder.is_dir():
        return ids
    for path in sorted(folder.glob("*.json")):
        try:
            receipt = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if receipt.get("capture_policy") != POLICY or receipt.get("date") != target:
            continue
        for attempt in receipt.get("attempts", []):
            if attempt.get("status") in PAID_STATUSES and attempt.get("schedule_event_id"):
                ids.add(str(attempt["schedule_event_id"]))
    return ids


def discover_events(api_key, status):
    import requests
    from scrape_sportsbook_props import BASE, SPORT
    resp = requests.get(f"{BASE}/{SPORT}/events", params={"apiKey": api_key, "dateFormat": "iso"}, timeout=20)
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, list):
        raise ValueError("Invalid events response")
    for key in ("used", "remaining", "last"):
        status["api_requests_" + key] = resp.headers.get("x-requests-" + key)
    return payload


def capture(target, tip_filter, ledger, clock=utcnow, schedule=read_schedule,
            discover=discover_events, fetch=None, receipts=RECEIPTS, skip=(), claim=None):
    import scrape_sportsbook_props as props
    now = clock()
    games = schedule_games(schedule(target), now, target)
    status = {"date": target, "capture_policy": POLICY, "started_at_utc": now.isoformat(),
              "http_calls": 0, "attempts": [], "api_requests_used": None,
              "api_requests_remaining": None, "api_requests_last": None}
    rows = []
    candidates = selected(games, tip_filter)
    previous = published_games(ledger, target)
    requested = paid_events(receipts, target) | {str(x) for x in skip}
    pending = []
    for game in candidates:
        if game["event_id"] in previous:
            status["attempts"].append({"game": game["game"], "schedule_event_id": game["event_id"],
                                       "status": "ALREADY_PUBLISHED"})
        elif game["event_id"] in requested:
            status["attempts"].append({"game": game["game"], "schedule_event_id": game["event_id"],
                                       "status": "ALREADY_REQUESTED"})
        else:
            pending.append(game)
    if pending:
        if not props.API_KEY:
            for game in pending:
                status["attempts"].append({"game": game["game"], "schedule_event_id": game["event_id"],
                                           "status": "MISSING_API_KEY"})
            pending = []
        else:
            try:
                events = discover(props.API_KEY, status)
            except Exception as exc:
                for game in pending:
                    status["attempts"].append({"game": game["game"], "schedule_event_id": game["event_id"],
                                               "status": "DISCOVERY_FAILED", "error_type": type(exc).__name__})
                response = getattr(exc, "response", None)
                if getattr(response, "status_code", None) in {401, 402, 403, 429}:
                    status["halted_http_status"] = response.status_code
                pending = []
    for game in pending:
        receipt = {"game": game["game"], "schedule_event_id": game["event_id"],
                   "schedule_commence_time": game["commence_time"]}
        status["attempts"].append(receipt)
        event = match_event(game, events, target)
        if event is None:
            receipt["status"] = "NO_UNIQUE_PROVIDER_EVENT"
            continue
        provider_tip = timestamp(event["commence_time"])
        cutoff = min(timestamp(game["commence_time"]), provider_tip)
        receipt.update({"provider_event_id": event["id"], "provider_commence_time": event["commence_time"],
                        "safe_cutoff": cutoff.isoformat()})
        if not MIN <= minutes(cutoff, clock()) <= MAX:
            receipt["status"] = "OUTSIDE_WINDOW_BEFORE_REQUEST"
            continue
        try:
            remaining = status.get("api_requests_remaining")
            if remaining is not None and int(remaining) < len(props.MARKETS):
                receipt["status"] = "INSUFFICIENT_QUOTA"
                continue
        except (ValueError, TypeError):
            pass
        try:
            # A fresh ESPN read prevents spending credits on an already-started
            # or rescheduled event. Recheck again after the odds response.
            before = schedule_games(schedule(target), clock(), target)
            if not verified_pregame(game, before, clock()) or not MIN <= minutes(cutoff, clock()) <= MAX:
                receipt["status"] = "SCHEDULE_CHANGED_OR_LATE"
                continue
        except Exception as exc:
            receipt.update(status="SCHEDULE_RECHECK_FAILED", error_type=type(exc).__name__)
            continue
        # No paid endpoint access without a successfully pushed reservation.
        try:
            if claim is None:
                raise RuntimeError("Closing capture requires a durable claim")
            token = claim(game["event_id"])
        except Exception as exc:
            receipt.update(status="CLAIM_BLOCKED", error_type=type(exc).__name__)
            status["claim_blocked"] = True
            break
        if token is None:
            receipt["status"] = "ALREADY_CLAIMED"
            continue
        receipt["claim_token"] = token
        # The git round trip can cross a cutoff or a reschedule.
        try:
            before = schedule_games(schedule(target), clock(), target)
            if not verified_pregame(game, before, clock()) or not MIN <= minutes(cutoff, clock()) <= MAX:
                receipt["status"] = "CLAIMED_NO_REQUEST_LATE"
                continue
        except Exception as exc:
            receipt.update(status="CLAIMED_NO_REQUEST_RECHECK_FAILED", error_type=type(exc).__name__)
            continue
        try:
            data = (fetch or props.fetch_event_props)({"event_id": event["id"]}, status)
            captured = clock()
            receipt["captured_at_utc"] = captured.isoformat()
        except Exception as exc:
            receipt.update(status="QUOTE_REQUEST_FAILED", error_type=type(exc).__name__)
            response = getattr(exc, "response", None)
            if getattr(response, "status_code", None) in {401, 402, 403, 429}:
                status["halted_http_status"] = response.status_code
                break
            continue
        if not data:
            receipt["status"] = "NO_QUOTES_RETURNED"
            continue
        if not same_provider_event(event, data):
            receipt["status"] = "PROVIDER_EVENT_CHANGED"
            continue
        try:
            final = schedule_games(schedule(target), clock(), target)
            checked = clock()
            if not verified_pregame(game, final, checked):
                receipt["status"] = "SCHEDULE_CHANGED_OR_LATE_AFTER_REQUEST"
                continue
        except Exception as exc:
            receipt.update(status="SCHEDULE_RECHECK_FAILED_AFTER_REQUEST", error_type=type(exc).__name__)
            continue
        receipt["schedule_verified_at_utc"] = checked.isoformat()
        accepted, rejected = accepted_rows(props.parse_event(data, target), game, event, captured, checked)
        receipt.update(status="CAPTURED" if accepted else "NO_VALID_PAIRED_QUOTES",
                       rows=len(accepted), rejected=rejected,
                       books=sorted({r["book_key"] for r in accepted}))
        rows.extend(accepted)
    status["completed_at_utc"] = clock().isoformat()
    status["rows"] = len(rows)
    status["candidate_games"] = len(candidates)
    status["captured_games"] = sum(r["status"] == "CAPTURED" for r in status["attempts"])
    attempted = {r["schedule_event_id"] for r in status["attempts"]}
    for game in candidates:
        if game["event_id"] not in attempted:
            status["attempts"].append({"game": game["game"], "schedule_event_id": game["event_id"],
                                       "status": ("NOT_ATTEMPTED_AFTER_CLAIM_BLOCK" if status.get("claim_blocked")
                                                  else "NOT_ATTEMPTED_AFTER_PROVIDER_HALT")})
    return games, rows, status


def write_bundle(root, target, run_key, games, rows, status):
    import pandas as pd
    from scrape_sportsbook_props import COLUMNS, add_no_vig
    raw = root / "raw"
    tracking = root / "tracking"
    raw.mkdir(parents=True, exist_ok=True)
    (tracking / "closing_schedule").mkdir(parents=True, exist_ok=True)
    receipt = tracking / "closing_receipts" / target
    receipt.mkdir(parents=True, exist_ok=True)
    df = add_no_vig(pd.DataFrame(rows, columns=COLUMNS + EXTRA_COLUMNS))
    df.to_csv(raw / f"sportsbook_props_closing_{target}.csv", index=False)
    (receipt / (run_key + ".json")).write_text(json.dumps(status, indent=2) + "\n")
    (tracking / "closing_schedule" / f"{target}.json").write_text(json.dumps(
        {"date": target, "generated_at_utc": status["started_at_utc"], "games": games}, indent=2) + "\n")
    (root / "manifest.json").write_text(json.dumps(
        {"date": target, "run_key": run_key, "policy": POLICY, "rows": len(rows)}, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["check", "wait", "capture"])
    parser.add_argument("--date", default="")
    parser.add_argument("--tip", default="")
    parser.add_argument("--out", type=Path, default=Path("closing_bundle"))
    parser.add_argument("--run-key", default="local")
    parser.add_argument("--ledger", type=Path, default=Path("data/history/nba_prop_closing_snapshots.jsonl"))
    args = parser.parse_args()
    if args.mode == "wait":
        print("eligible=" + str(wait_for_tip(args.tip)).lower())
        return
    target = resolve_target_date(args.date)
    if target != resolve_target_date() or not in_season(target):
        if args.mode == "check":
            print("eligible=false")
            return
        raise SystemExit("Capture requires active Eastern slate")
    if args.mode == "check":
        games = schedule_games(read_schedule(target), utcnow(), target)
        print("eligible=" + str(bool(selected(games, args.tip))).lower())
        return
    raise SystemExit("Paid capture must use closing_slate.py with durable claims")


if __name__ == "__main__":
    main()
