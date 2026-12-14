"""Plan bounded, odds-free final availability follow-ups from a fresh pre-tip run."""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

MINUTES_MIN = 5
MINUTES_TARGET = 13
MAX_WAIT_MINUTES = 90


def utcnow():
    return datetime.now(timezone.utc)


def stamp(value):
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Timezone required")
    return dt.astimezone(timezone.utc)


def plan_followups(payload, run_started, run_finished, now):
    """Only forecasts produced by this completed run; one entry per distinct tip."""
    try:
        started, finished, generated = map(stamp, (run_started, run_finished, payload["generated"]))
        date = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
        if payload.get("date") != date or not started <= generated <= finished <= now:
            return []
    except (KeyError, TypeError, ValueError):
        return []
    tips = set()
    for game in payload.get("games", []):
        try:
            tip = stamp(game["tip"])
        except (KeyError, ValueError, TypeError):
            continue
        minutes = (tip - now).total_seconds() / 60
        if MINUTES_MIN <= minutes <= MAX_WAIT_MINUTES + MINUTES_TARGET:
            tips.add(tip)
    return [{"date": date, "tip": t.isoformat()} for t in sorted(tips)]


def wait_for_tip(tip, clock=utcnow, sleep=time.sleep):
    """Do not wait indefinitely or start a late capture."""
    tip = stamp(tip)
    seconds = (tip - clock()).total_seconds()
    if seconds < MINUTES_MIN * 60 or seconds > (MAX_WAIT_MINUTES + MINUTES_TARGET) * 60:
        return False
    wait = max(0, seconds - MINUTES_TARGET * 60)
    if wait:
        sleep(wait)
    remaining = (tip - clock()).total_seconds() / 60
    return MINUTES_MIN <= remaining <= 20


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="mode", required=True)
    plan = sub.add_parser("plan")
    plan.add_argument("--run-started", required=True)
    plan.add_argument("--run-finished", required=True)
    plan.add_argument("--root", type=Path, default=Path("predictions"))
    wait = sub.add_parser("wait")
    wait.add_argument("--tip", required=True)
    args = parser.parse_args()
    if args.mode == "wait":
        print("eligible=" + ("true" if wait_for_tip(args.tip) else "false"))
        return
    now = utcnow()
    date = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    path = args.root / f"pretip_{date}.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        payload = {}
    entries = plan_followups(payload, args.run_started, args.run_finished, now)
    print("matrix=" + json.dumps({"include": entries}, separators=(",", ":")))
    print("found=" + ("true" if entries else "false"))


if __name__ == "__main__":
    main()
