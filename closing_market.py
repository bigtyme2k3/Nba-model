"""Append-only exact-book NBA closing evidence from schedule-verified captures.

Existing ledger rows are preserved. New rows must carry the dual-source
pregame cutoff and observed timestamps; no timestamp is synthesized on replay.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from closing_capture import BOOKS, MIN, MAX, POLICY, MAX_TIP_DIFFERENCE, team
from game_markets import number, timestamp, valid_price

OUT = Path("data/history/nba_prop_closing_snapshots.jsonl")
STATUS = Path("data/tracking/closing_market_status.json")


def clean(value):
    return None if pd.isna(value) else value


def snapshot_id(row: dict) -> str:
    raw = "|".join(map(str, [
        row.get("game_date"), row.get("event_id"), row.get("player"),
        row.get("stat"), row.get("book_key"), row.get("side"),
        row.get("line"), row.get("price"), row.get("captured_at_utc"),
    ]))
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def existing_ids(path=None):
    path = path or OUT
    if not path.exists():
        return set()
    ids = set()
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            # A damaged canonical ledger must not silently be extended.
            ids.add(json.loads(line)["closing_snapshot_id"])
    return ids


def minutes_to_tip(commence_time, captured):
    tip, cap = timestamp(commence_time), timestamp(captured)
    return round((tip-cap).total_seconds()/60, 3) if tip and cap else None


def verified_row(row, target):
    from zoneinfo import ZoneInfo
    required = ("event_id", "schedule_event_id", "player", "book_key",
                "side", "stat", "market_key", "home_team", "away_team")
    if any(not str(row.get(k) or "").strip() for k in required):
        return None
    if row.get("capture_policy") != POLICY or str(row.get("game_date")) != target:
        return None
    cap = timestamp(row.get("scraped_at"))
    espn = timestamp(row.get("schedule_commence_time"))
    provider = timestamp(row.get("provider_commence_time"))
    cutoff = timestamp(row.get("commence_time"))
    update = timestamp(row.get("last_update"))
    checked = timestamp(row.get("schedule_verified_at_utc"))
    if not all((cap, espn, provider, cutoff, update, checked)):
        return None
    if (cutoff != min(espn, provider) or abs((espn-provider).total_seconds()) > MAX_TIP_DIFFERENCE * 60
            or not all(t.astimezone(ZoneInfo("America/New_York")).date().isoformat() == target
                       for t in (espn, provider))
            or not MIN <= (cutoff-cap).total_seconds()/60 <= MAX
            or not cap <= checked or not MIN <= (cutoff-checked).total_seconds()/60 <= MAX
            or not 0 <= (cap-update).total_seconds() <= 1800):
        return None
    home, away = team(row["home_team"]), team(row["away_team"])
    line, price = number(row.get("line")), number(row.get("price"))
    probability = number(row.get("no_vig_probability"))
    implied = number(row.get("implied_probability"))
    overround = number(row.get("pair_overround"))
    book, side, stat = row["book_key"], str(row["side"]).upper(), str(row["stat"]).upper()
    if (not home or not away or home == away or line is None or not valid_price(price)
            or probability is None or not 0 < probability < 1
            or implied is None or not 0 < implied < 1 or overround is None
            or book not in BOOKS or side not in {"OVER", "UNDER"}
            or {"PTS": "player_points", "REB": "player_rebounds", "AST": "player_assists",
                "THREES": "player_threes", "PRA": "player_points_rebounds_assists"}.get(stat) != row["market_key"]):
        return None
    out = {"capture_class": "SPORTSBOOK_PROP_CLOSE", "game_date": target,
           "event_id": str(row["event_id"]), "commence_time": cutoff.isoformat(),
           "game": away + " @ " + home, "home_team": home, "away_team": away,
           "player": str(row["player"]), "stat": stat, "market_key": row["market_key"],
           "side": side, "line": line, "price": int(price),
           "book": str(row.get("book") or book), "book_key": book,
           "implied_probability": implied, "no_vig_probability": probability,
           "pair_overround": overround, "book_last_update": update.isoformat(),
           "source": str(row.get("source") or "the-odds-api"),
           "captured_at_utc": cap.isoformat(), "minutes_to_tip": minutes_to_tip(cutoff, cap),
           "schedule_event_id": str(row["schedule_event_id"]),
           "schedule_commence_time": espn.isoformat(), "provider_commence_time": provider.isoformat(),
           "schedule_verified_at_utc": checked.isoformat(), "capture_policy": POLICY}
    out["closing_snapshot_id"] = snapshot_id(out)
    return out


def append_verified(df, target, path):
    groups = defaultdict(list)
    rejected = 0
    for raw in df.to_dict("records"):
        row = verified_row({k: clean(v) for k, v in raw.items()}, target)
        if row is None:
            rejected += 1
            continue
        key = tuple(row[k] for k in ("event_id", "schedule_event_id", "player", "stat",
                                    "book_key", "line", "captured_at_utc"))
        groups[key].append(row)
    rows = []
    for pair in groups.values():
        if len(pair) != 2 or {r["side"] for r in pair} != {"OVER", "UNDER"}:
            rejected += len(pair)
            continue
        if abs(sum(r["no_vig_probability"] for r in pair) - 1) > 1e-6:
            rejected += len(pair)
            continue
        rows.extend(pair)
    seen = existing_ids(path)
    new = []
    for row in rows:
        key = row["closing_snapshot_id"]
        if key not in seen:
            seen.add(key)
            new.append(row)
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            for row in new:
                fh.write(json.dumps(row, allow_nan=False) + "\n")
    return rows, new, rejected


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", required=True)
    parser.add_argument("--input", required=True, help="Verified capture CSV, not a legacy or current quote file")
    args = parser.parse_args()
    path = Path(args.input)
    df = pd.read_csv(path, dtype={"event_id": str, "schedule_event_id": str})
    rows, new, rejected = append_verified(df, args.date, OUT)
    mins = [r["minutes_to_tip"] for r in rows]
    status = {
        "status": "READY" if rows else "NO_VALID_ROWS",
        "date": args.date, "input": str(path),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "candidate_rows": len(df), "accepted_rows": len(rows), "rejected_rows": rejected,
        "new_rows": len(new), "books": sorted({r["book_key"] for r in rows}),
        "players": len({r["player"] for r in rows}),
        "min_minutes_to_tip": min(mins) if mins else None,
        "max_minutes_to_tip": max(mins) if mins else None,
        "ledger": str(OUT), "policy": POLICY,
    }
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    STATUS.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(status, indent=2))


if __name__ == "__main__":
    main()
