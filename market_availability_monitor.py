"""Offline, advisory market-availability observations from existing quote archives.

No networking, model inputs, status overrides, execution or publication. Missing
quotes in the filtered closing archive are NOT proof of a pulled market or OUT.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from teams import TEAM_ALIASES

BOOKS = frozenset({"fanduel", "draftkings", "fanatics"})
STAT_MARKETS = {"pts": "player_points", "reb": "player_rebounds", "ast": "player_assists",
                "threes": "player_threes", "pra": "player_points_rebounds_assists"}
# Frozen discovery rules, not calibrated probabilities or production thresholds.
MATERIAL = {"pts": 2.0, "reb": 1.0, "ast": 1.0, "threes": 0.5, "pra": 2.0}
POLICY = "MARKET_AVAILABILITY_SHADOW_V1"
CLOSE_POLICY = "ESPN_AND_ODDS_EARLIEST_TIP_V1"
NY = ZoneInfo("America/New_York")
MAX_AGE = timedelta(minutes=30)
MIN_PEERS = 3
PEER_RETENTION = .8


def stamp(value):
    t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if t.tzinfo is None or t.utcoffset() is None:
        raise ValueError("timestamp must include offset")
    return t


def grouped(rows, key):
    out = defaultdict(list)
    for row in rows:
        out[key(row)].append(row)
    return out


def one(rows, field):
    vals = {r.get(field) for r in rows}
    if len(vals) != 1 or not next(iter(vals)):
        raise ValueError(f"missing or inconsistent {field}")
    return next(iter(vals))


def number(value):
    n = float(value)
    if not math.isfinite(n):
        raise ValueError("nonfinite number")
    return n


def canonical_team(value):
    """Use only the repository's explicit aliases; no substring/fuzzy matching."""
    return TEAM_ALIASES.get(str(value or "").strip())


def verified_event(early, late, receipts, slate):
    """Match archived pair to one exact, complete, current-policy close receipt."""
    if len(receipts) != 1:
        raise ValueError("missing or duplicate closing receipt")
    r = receipts[0]
    if r.get("status") != "CAPTURED" or not r.get("claim_token") or r.get("rows") != len(late):
        raise ValueError("closing receipt incomplete or row count mismatch")
    if (one(early, "game_date") != slate or one(late, "game_date") != slate
            or one(early, "source") != "the-odds-api" or one(late, "source") != "the-odds-api"
            or one(late, "capture_policy") != CLOSE_POLICY):
        raise ValueError("source/slate/policy mismatch")
    event = one(early, "event_id")
    if event != one(late, "event_id") or event != r.get("provider_event_id"):
        raise ValueError("provider event mismatch")
    home, away = (canonical_team(one(early, field)) for field in ("home_team", "away_team"))
    late_pair = tuple(canonical_team(one(late, field)) for field in ("home_team", "away_team"))
    receipt_pair = tuple(canonical_team(n) for n in str(r.get("game") or "").split(" @ "))
    if not home or not away or home == away or (home, away) != late_pair or receipt_pair != (away, home):
        raise ValueError("team identity mismatch")
    if one(late, "schedule_event_id") != str(r.get("schedule_event_id")):
        raise ValueError("schedule event mismatch")
    schedule = stamp(r["schedule_commence_time"])
    provider = stamp(r["provider_commence_time"])
    cutoff = min(schedule, provider)
    if (schedule.astimezone(NY).date().isoformat() != slate
            or abs(schedule - provider) > MAX_AGE
            or cutoff != stamp(r["safe_cutoff"])
            or stamp(one(early, "commence_time")) != provider
            or stamp(one(late, "provider_commence_time")) != provider
            or stamp(one(late, "schedule_commence_time")) != schedule
            or stamp(one(late, "commence_time")) != cutoff):
        raise ValueError("schedule mismatch or changed tip")
    t0, t1 = stamp(one(early, "scraped_at")), stamp(one(late, "scraped_at"))
    checked = stamp(r["schedule_verified_at_utc"])
    if (t1 != stamp(r["captured_at_utc"]) or checked != stamp(one(late, "schedule_verified_at_utc"))
            or not t0 < t1 <= checked < cutoff
            or t0.astimezone(NY).date().isoformat() != slate
            or not all(8 <= (cutoff - t).total_seconds() / 60 <= 25 for t in (t1, checked))):
        raise ValueError("invalid or post-tip timing")
    return home, away, schedule, cutoff, t0, t1


def pairs(rows):
    """One unique, fresh two-sided market per exact player/stat/book. Reject alts."""
    scopes = grouped([r for r in rows if r.get("book_key") in BOOKS],
                     lambda r: (r.get("player"), r.get("stat"), r.get("book_key")))
    out, rejected = {}, 0
    for key, rr in scopes.items():
        player, stat, _ = key
        try:
            if not isinstance(player, str) or not player.strip() or player != player.strip() or stat not in STAT_MARKETS:
                raise ValueError("invalid name or stat")
            if len(rr) != 2 or {r.get("side") for r in rr} != {"OVER", "UNDER"}:
                raise ValueError("unpaired or ambiguous")
            line = number(one(rr, "line"))
            if line < 0 or any(r.get("market_key") != STAT_MARKETS[stat] for r in rr):
                raise ValueError("invalid line or market")
            for r in rr:
                price = number(r.get("price"))
                age = stamp(r.get("scraped_at")) - stamp(r.get("last_update"))
                if abs(price) < 100 or not price.is_integer() or not timedelta(0) <= age <= MAX_AGE:
                    raise ValueError("bad price or stale quote")
            over = next(r for r in rr if r["side"] == "OVER")
            under = next(r for r in rr if r["side"] == "UNDER")
            out[key] = {"line": line, "over_price": int(float(over["price"])),
                        "under_price": int(float(under["price"])),
                        "over_last_update": over["last_update"], "under_last_update": under["last_update"]}
        except (ValueError, TypeError, KeyError, OverflowError):
            rejected += 1
    return out, rejected


def line_movements(before, after):
    by_player = defaultdict(list)
    joint = before.keys() & after.keys()
    for player, stat, book in sorted(joint):
        a, b = before[player, stat, book], after[player, stat, book]
        by_player[player, stat].append({"book": book, "before": a, "after": b,
                                     "delta": b["line"] - a["line"]})
    signals = []
    for (player, stat), rows in sorted(by_player.items()):
        pos = [r for r in rows if r["delta"] > 0]
        neg = [r for r in rows if r["delta"] < 0]
        # Opposing directions are not consensus; zero is neutral.
        agreeing = pos if len(pos) >= 2 and not neg else neg if len(neg) >= 2 and not pos else []
        if not agreeing:
            continue
        material = sum(abs(r["delta"]) >= MATERIAL[stat] for r in agreeing) >= 2
        signals.append({"type": "CROSS_BOOK_LINE_MOVE", "player": player, "stat": stat,
                        "direction": "UP" if agreeing[0]["delta"] > 0 else "DOWN",
                        "material": material, "review_priority": "MEDIUM" if material else "INFO",
                        "books": rows})
    return len(joint), signals


def name_token(value):
    # Suppression only: potential spelling/punctuation variants never create an alert.
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold()) if c.isalnum())


def missing_observations(before, after, later_rows):
    """Conservative candidate: raw accepted-close absence is not a suspension."""
    observed = {name_token(r["player"]) for r in later_rows
                if isinstance(r.get("player"), str)}  # even rejected/non-core rows suppress
    early_players = defaultdict(lambda: defaultdict(set))
    peers0, peers1 = defaultdict(set), defaultdict(set)
    for p, s, b in before:
        early_players[p][b].add(s)
        peers0[b, s].add(p)
    for p, s, b in after:
        peers1[b, s].add(p)
    candidates, warnings, observations = [], [], []
    for player, by_book in sorted(early_players.items()):
        present = name_token(player) in observed
        supported = []
        for book, stats in sorted(by_book.items()):
            if len(stats) < 2:
                continue
            coverage = []
            for stat in sorted(stats):
                peers = peers0[book, stat] - {player}
                retained = peers & peers1[book, stat]
                coverage.append({"stat": stat, "before_peers": len(peers), "retained_peers": len(retained)})
            if all(x["before_peers"] >= MIN_PEERS and x["retained_peers"] / x["before_peers"] >= PEER_RETENTION for x in coverage):
                supported.append({"book": book, "coverage": coverage})
        assessable = len(supported) >= 2
        observations.append({"player": player, "status": ("OBSERVED_CLOSE" if present else "NOT_OBSERVED_REVIEW")
                             if assessable else "INSUFFICIENT_PEER_COVERAGE",
                             "supporting_books": [b["book"] for b in supported]})
        if present:
            continue
        if assessable:
            candidates.append({"type": "NOT_OBSERVED_IN_ACCEPTED_CLOSE", "player": player,
                               "review_priority": "HIGH", "books": supported,
                               "reason": "FILTERED_ARCHIVE_ABSENCE_NOT_CONFIRMED_WITHDRAWAL"})
        else:
            warnings.append({"type": "INSUFFICIENT_PEER_COVERAGE", "player": player})
    return candidates, warnings, observations


def team_clusters(forecast, slate, home, away, schedule, t0, t1, movements):
    """Optional prior forecast identity context, never an injury or minutes inference."""
    if forecast is None:
        return [], "NO_PRIOR_ROSTER_CONTEXT"
    try:
        if forecast.get("date") != slate or not t0 <= stamp(forecast["generated"]) <= t1:
            raise ValueError("wrong or future forecast")
        matches = [g for g in forecast.get("games", []) if canonical_team(g.get("home", {}).get("name")) == home
                   and canonical_team(g.get("away", {}).get("name")) == away and stamp(g["tip"]) == schedule]
        if len(matches) != 1:
            raise ValueError("no unique game")
        players = grouped(matches[0].get("props", []), lambda p: p.get("player"))
        teams = {name: canonical_team(rr[0].get("team")) for name, rr in players.items()
                 if name and len(rr) == 1 and canonical_team(rr[0].get("team")) in {home, away}}
        by_team = defaultdict(set)
        for m in movements:
            if m["material"] and m["direction"] == "UP" and m["player"] in teams:
                by_team[teams[m["player"]]].add(m["player"])
        return [{"type": "TEAM_MARKET_UPWARD_CLUSTER", "team": team, "players": sorted(ps),
                 "review_priority": "INFO", "reason": "CORRELATION_NOT_CAUSAL"}
                for team, ps in sorted(by_team.items()) if len(ps) >= 2], "PRIOR_FORECAST_IDENTITY_CONTEXT"
    except (ValueError, TypeError, KeyError, AttributeError):
        return [], "UNVERIFIED_PRIOR_ROSTER_CONTEXT"


def analyze(early, late, receipt, slate, forecast=None):
    date.fromisoformat(slate)
    if (receipt.get("date") != slate or receipt.get("capture_policy") != CLOSE_POLICY
            or receipt.get("rows") != len(late)):
        raise ValueError("wrong/incomplete closing archive or receipt")
    captured = [r for r in receipt.get("attempts", []) if r.get("status") == "CAPTURED"]
    try:
        if sum(r["rows"] for r in captured) != len(late):
            raise ValueError("closing receipt attempt totals mismatch")
    except (KeyError, TypeError):
        raise ValueError("invalid closing receipt attempt totals") from None
    schedule_ids = grouped(captured, lambda r: str(r.get("schedule_event_id") or ""))
    duplicate_schedule_events = {r.get("provider_event_id") for sid, rr in schedule_ids.items()
                                 if not sid or len(rr) != 1 for r in rr}
    early_events = grouped(early, lambda r: r.get("event_id"))
    late_events = grouped(late, lambda r: r.get("event_id"))
    receipts = grouped(receipt.get("attempts", []), lambda r: r.get("provider_event_id"))
    games = []
    for event in sorted(early_events.keys() | late_events.keys() | receipts.keys(), key=str):
        e, l = early_events.get(event, []), late_events.get(event, [])
        g = {"event_id": event, "status": "NOT_COMPARABLE", "signals": [], "warnings": []}
        games.append(g)
        if event in duplicate_schedule_events:
            g["warnings"].append({"type": "AMBIGUOUS_SCHEDULE_IDENTITY"})
            continue
        if not event or not e or not l:
            g["warnings"].append({"type": "MISSING_EVENT_SNAPSHOT"})
            continue
        try:
            home, away, schedule, cutoff, t0, t1 = verified_event(e, l, receipts.get(event, []), slate)
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            g["warnings"].append({"type": "UNVERIFIED_EVENT", "reason": str(exc)})
            continue
        before, reject0 = pairs(e)
        after, reject1 = pairs(l)
        count, moves = line_movements(before, after)
        missing, warnings, observations = missing_observations(before, after, l)
        clusters, roster_status = team_clusters(forecast, slate, home, away, schedule, t0, t1, moves)
        active0 = {b for _, _, b in before}; active1 = {b for _, _, b in after}
        for book in sorted(BOOKS - (active0 & active1)):
            warnings.append({"type": "MISSING_VALID_BOOK_COVERAGE", "book": book})
        g.update(game=f"{away} @ {home}", status="COMPARED" if count else "NO_COMPARABLE_QUOTES",
                 home_team=home, away_team=away, schedule_event_id=one(l, "schedule_event_id"),
                 scheduled_tip=schedule.isoformat(), player_observations=observations,
                 earlier_at=t0.isoformat(), later_at=t1.isoformat(), safe_cutoff=cutoff.isoformat(),
                 earlier_pairs=len(before), later_pairs=len(after), rejected_earlier_scopes=reject0,
                 rejected_later_scopes=reject1, comparable_markets=count,
                 roster_context=roster_status, signals=moves + missing + clusters, warnings=warnings)
    return {"date": slate, "policy": POLICY, "research_only": True, "model_override": False,
            "eligibility_authority": False, "api_requests": 0,
            "comparison": "EARLIER_PROVIDER_ROWS_TO_VERIFIED_FILTERED_CLOSE",
            "games_compared": sum(g["status"] == "COMPARED" for g in games),
            "comparable_markets": sum(g.get("comparable_markets", 0) for g in games),
            "cross_book_moves": sum(s["type"] == "CROSS_BOOK_LINE_MOVE" for g in games for s in g["signals"]),
            "material_moves": sum(s["type"] == "CROSS_BOOK_LINE_MOVE" and s["material"] for g in games for s in g["signals"]),
            "not_observed_candidates": sum(s["type"] == "NOT_OBSERVED_IN_ACCEPTED_CLOSE" for g in games for s in g["signals"]),
            "team_clusters": sum(s["type"] == "TEAM_MARKET_UPWARD_CLUSTER" for g in games for s in g["signals"]),
            "games": games}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--date", required=True)
    for key in ("earlier", "closing", "receipt", "forecast"):
        p.add_argument("--" + key, type=Path, required=key != "forecast")
    args = p.parse_args()
    def read_csv(path):
        with path.open(newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    report = analyze(read_csv(args.earlier), read_csv(args.closing), json.loads(args.receipt.read_text()),
                     args.date, json.loads(args.forecast.read_text()) if args.forecast else None)
    # Stdout only. Never mutates an input or writes to tracked production paths.
    report["input_sha256"] = {key: hashlib.sha256(path.read_bytes()).hexdigest()
                              for key in ("earlier", "closing", "receipt", "forecast") if (path := getattr(args, key))}
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
