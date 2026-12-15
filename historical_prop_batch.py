"""Bounded, research-only historical prop batch. No mutable model output."""
from __future__ import annotations

import argparse
import csv
import json
import os
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from historical_prop_pilot import (
    BOOKS, EPOCH, MARKETS, POLICY, Client, Halt, compare, identity, iso,
    match_event, norm, quotes, snapshot_valid, team, timestamp, MAX_TIP_DIFFERENCE,
)
import odds_quota

DATES = tuple(f"2026-12-{day:02d}" for day in range(8, 14))
MAX_CREDITS = 1200
MANIFEST = Path("research/historical_prop_batch_2026-12-08_13_schedule.json")
EARLIER_DATES = tuple((date(2026, 11, 27)+timedelta(days=i)).isoformat() for i in range(11))
EARLIER_MANIFEST = Path("research/historical_prop_batch_2026-11-27_12-07_schedule.json")
BATCHES = {
    "dec08_13": (DATES, MANIFEST, 500),
    "nov27_dec07": (EARLIER_DATES, EARLIER_MANIFEST, MAX_CREDITS),
}
FORWARD = Path("data/history/nba_forward_predictions.jsonl")
CLV = Path("data/tracking/nba_prop_clv.csv")
STAT_MARKET = {v: k for k, v in MARKETS.items()}
ET = ZoneInfo("America/New_York")


def game_key(game):
    names = str(game or "").split(" @ ")
    if len(names) != 2 or not all(team(x) for x in names) or team(names[0]) == team(names[1]):
        return None
    return norm(" @ ".join(team(x) for x in names))


def plan(root, dates=DATES, manifest_path=MANIFEST):
    """Read only immutable entries, pregame forecast schedule receipts, and live CLV IDs."""
    manifest = json.loads((root / manifest_path).read_text())
    schedules = {}
    for r in manifest["games"]:
        key = (r["date"], game_key(r["game"]))
        tip = timestamp(r["tip"])
        published = timestamp(r["commit_time"])
        generated = timestamp(r["forecast_generated_at"])
        if (key in schedules or key[0] not in dates or not key[1] or not tip or
                tip.astimezone(ET).date().isoformat() != key[0] or
                not generated or not published or generated > published or
                published > tip-timedelta(minutes=18) or len(r["source_commit"]) != 40):
            raise ValueError("Invalid or duplicate pregame schedule receipt")
        schedules[key] = r

    with (root / CLV).open(newline="") as f:
        live = {r["prediction_id"] for r in csv.DictReader(f)
                if r["close_matched"].lower() == "true" and r["date"] in dates}
    entries, seen, skipped, grouped = [], set(), [], defaultdict(list)
    with (root / FORWARD).open() as f:
        for line in f:
            e = json.loads(line)
            if (e.get("date") not in dates or e.get("evidence_epoch") != EPOCH
                    or e.get("market") != "PROP" or e.get("decision") != "BET"):
                continue
            pid = e.get("prediction_id")
            if not pid or pid in seen:
                raise ValueError("Missing or duplicate immutable prediction ID")
            seen.add(pid)
            entries.append(e)
            key = (e["date"], game_key(e.get("game")))
            r = schedules.get(key)
            generated = timestamp(e.get("prediction_generated_at_utc"))
            reason = (
                "ALREADY_LIVE_MATCHED" if pid in live else
                "UNSUPPORTED_MARKET_OR_BOOK" if e.get("stat") not in STAT_MARKET or e.get("sportsbook_key") not in BOOKS else
                "NO_PRE_GAME_FORECAST_SCHEDULE" if not r else
                "ENTRY_TOO_LATE_OR_UNKNOWN" if not generated or generated > timestamp(r["tip"])-timedelta(minutes=18) else
                None
            )
            if reason:
                skipped.append({"prediction_id": pid, "date": e["date"], "game": e["game"], "reason": reason})
            else:
                grouped[key].append(e)
    games = []
    for key, es in grouped.items():
        r = schedules[key]
        markets = sorted({STAT_MARKET[e["stat"]] for e in es})
        books = sorted({e["sportsbook_key"] for e in es})
        games.append({**r, "markets": markets, "books_requested": books,
                      "entry_count": len(es), "entries": es, "quote_credit_cap": 10*len(markets)})
    games.sort(key=lambda r: (r["tip"], r["game"]))
    # Discovery is shared for games with the same saved tip.
    groups = {g["tip"] for g in games}
    projected = len(groups) + sum(g["quote_credit_cap"] for g in games)
    return {"dates": list(dates), "all_entries": len(entries), "skipped": skipped,
            "games": games, "projected_max_credits": projected,
            "discoveries": len(groups), "target_entries": sum(g["entry_count"] for g in games),
            "market_requests": sum(len(g["markets"]) for g in games)}


def plan_summary(p):
    return {"dates": p["dates"], "all_entries": p["all_entries"],
            "target_entries": p["target_entries"], "games_planned": len(p["games"]),
            "discovery_requests": p["discoveries"], "requested_event_markets": p["market_requests"],
            "projected_max_credits": p["projected_max_credits"],
            "skips": dict(Counter(r["reason"] for r in p["skipped"]))}


def run(p, client):
    report = {"policy": POLICY, "promotion_eligible": False, "plan": plan_summary(p),
              "skipped_entries": p["skipped"], "retrieved_at_utc": iso(datetime.now(timezone.utc)),
              "games": [], "comparisons": [], "halt": None}
    discoveries = {}
    try:
        for g in p["games"]:
            tip = timestamp(g["tip"])
            away, home = (team(x) for x in g["game"].split(" @ "))
            result = {k: v for k, v in g.items() if k != "entries"}
            result["status"] = "PENDING"
            report["games"].append(result)
            discover_at = tip - timedelta(minutes=45)
            need = g["quote_credit_cap"] + (discover_at not in discoveries)
            if client.reserved + need > client.cap:
                raise Halt("CREDIT_CAP_BEFORE_GAME")
            if client.remaining is None or client.remaining-need < odds_quota.reserve():
                raise Halt("QUOTA_RESERVE_OR_UNKNOWN")
            if discover_at not in discoveries:
                payload = client.get("/events", {"date": iso(discover_at), "dateFormat": "iso"}, 1)
                taken = timestamp(payload.get("timestamp"))
                if not taken or taken > discover_at or (discover_at-taken).total_seconds() > 300:
                    raise Halt("INVALID_DISCOVERY_SNAPSHOT")
                discoveries[discover_at] = payload.get("data", [])
            event = match_event(discoveries[discover_at], home, away, tip)
            if not event:
                result["status"] = "NO_UNIQUE_HISTORICAL_EVENT"
                continue
            provider_tip = timestamp(event["commence_time"])
            cutoff = min(tip, provider_tip)
            request = cutoff - timedelta(minutes=18)
            # Never request quotes if every entry was created after the request.
            eligible = [e for e in g["entries"] if timestamp(e["prediction_generated_at_utc"]) <= request]
            if not eligible:
                result["status"] = "ALL_ENTRIES_AFTER_PROVIDER_CUTOFF"
                continue
            markets = sorted({STAT_MARKET[e["stat"]] for e in eligible})
            books = sorted({e["sportsbook_key"] for e in eligible})
            result.update(provider_event_id=event["id"], provider_discovery_tip=iso(provider_tip),
                          requested_snapshot=iso(request), actual_markets_requested=markets,
                          actual_books_requested=books)
            payload = client.get("/events/" + event["id"] + "/odds",
                                 {"date": iso(request), "dateFormat": "iso", "oddsFormat": "american",
                                  "bookmakers": ",".join(books), "markets": ",".join(markets)}, 10*len(markets))
            qe = payload.get("data") or {}
            actual_tip = timestamp(qe.get("commence_time"))
            if (not actual_tip or not identity(qe, home, away) or qe.get("id") != event["id"]
                    or abs((actual_tip-tip).total_seconds()) > MAX_TIP_DIFFERENCE*60
                    or not snapshot_valid(payload, request, min(cutoff, actual_tip))):
                result["status"] = "INVALID_SNAPSHOT_OR_EVENT"
                continue
            taken = timestamp(payload["timestamp"])
            pairs = quotes(qe, taken)
            result.update(status="VALID_HISTORICAL_SNAPSHOT" if pairs else "NO_VALID_PAIRS",
                          historical_snapshot_utc=iso(taken), provider_quote_tip=iso(actual_tip),
                          minutes_before_earliest_tip=round((min(cutoff,actual_tip)-taken).total_seconds()/60,3))
            comparisons = [{**compare(e,pairs,taken), "date": g["date"]} for e in g["entries"]]
            report["comparisons"].extend(comparisons)
            result["matched_entries"] = sum(x["close_matched"] for x in comparisons)
    except Halt as exc:
        report["halt"] = str(exc)
    # Explicitly count unattempted/no-valid-event rows, not just successful comparisons.
    compared = {r["prediction_id"] for r in report["comparisons"]}
    statuses = {(r["date"], r["game"]):r["status"] for r in report["games"]}
    for g in p["games"]:
        for e in g["entries"]:
            if e["prediction_id"] not in compared:
                report["comparisons"].append({**compare(e,{},timestamp(g["tip"])),
                                              "date":g["date"], "reason":statuses.get((g["date"],g["game"]),"NOT_ATTEMPTED")})
    matched = [r for r in report["comparisons"] if r["close_matched"]]
    decided = [r for r in matched if r["beat_close"] is not None]
    report["requests"] = client.requests
    report["summary"] = {**report["plan"], "games_valid": sum(r["status"]=="VALID_HISTORICAL_SNAPSHOT" for r in report["games"]),
                         "matched":len(matched), "beat_close":sum(r["beat_close"] for r in decided),
                         "beat_close_denominator":len(decided), "credits_confirmed":client.confirmed,
                         "credits_reserved_upper_bound":client.reserved,"remaining_last_observed":client.remaining,
                         "by_date":{d:{"target_entries":sum(r["date"]==d for r in report["comparisons"]),
                                       "matched":sum(r["date"]==d for r in matched),
                                       "beat_close":sum(r["date"]==d and r["beat_close"] for r in decided),
                                       "beat_close_denominator":sum(r["date"]==d for r in decided)} for d in p["dates"]},
                         "unmatched_reasons":dict(Counter(r.get("reason","UNKNOWN") for r in report["comparisons"] if not r["close_matched"]))}
    return report


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--batch", choices=tuple(BATCHES), default="dec08_13")
    p.add_argument("--max-credits",type=int)
    p.add_argument("--out",type=Path)
    p.add_argument("--plan-only",action="store_true")
    a = p.parse_args()
    dates, manifest, cap = BATCHES[a.batch]
    if a.max_credits is None:
        a.max_credits = cap
    if not 1 <= a.max_credits <= cap:
        p.error(f"cap must be 1..{cap} for selected batch")
    planned = plan(Path("."), dates, manifest)
    print(json.dumps(plan_summary(planned),indent=2))
    if a.plan_only:
        return
    if not a.out:
        p.error("--out required for paid run")
    key = os.getenv("ODDS_API_KEY")
    if not key:
        raise SystemExit("ODDS_API_KEY not available")
    report = run(planned,Client(key,a.max_credits,odds_quota.last_remaining()))
    a.out.parent.mkdir(parents=True,exist_ok=True)
    a.out.write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps({"summary":report["summary"],"halt":report["halt"]},indent=2))
    if report["halt"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
