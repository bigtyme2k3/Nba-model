"""Slate-long closing capture runner: one job captures every game at T-18.

GitHub's own cron starts the old ten-minute capture only every several hours,
so most 8-25 minute capture windows were never visited. This runner is started
once (after a pre-tip refresh run completes, or by hand), then stays alive and
captures each distinct tip time itself.

Safety properties:
- Each loop re-reads the ESPN schedule, so delayed tips are re-planned and
  postponed, canceled or started games are dropped (they are no longer pregame).
- One paid request per game: events with a published paid receipt on the
  latest main, or a paid attempt in this run, are never requested again.
  An unpaid skip (for example no unique provider event yet) may be retried
  inside the same window, at most UNPAID_RETRIES times per game.
- Every capture is published to main straight away, before the next one.
- GitHub jobs end after six hours, so a runner stops planning past its
  deadline and asks for a relay run to carry on with the remaining tips.
- A provider halt (401/402/403/429) stops all further paid requests.

The capture itself is closing_capture.capture, unchanged: same windows, same
five markets, same dual-source cutoff and pairing rules.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import closing_capture as cc
from game_markets import timestamp

POLL = 10            # minutes between schedule re-reads while waiting
RETRY_GAP = 2        # minutes between unpaid retries of the same tip
UNPAID_RETRIES = 3   # unpaid capture attempts per game before giving up
PUBLISH_RETRIES = 3


def now_utc():
    return datetime.now(timezone.utc)


def pending_tips(games, now, done):
    """Distinct ESPN tips still capturable: pregame, not finished, not too late."""
    tips = set()
    for game in games:
        if not game["pregame"] or game["event_id"] in done:
            continue
        tip = timestamp(game["commence_time"])
        if cc.minutes(tip, now) >= cc.MIN:
            tips.add(tip)
    return sorted(tips)


def missed_games(games, now, done):
    """Pregame games whose window has passed without a paid request."""
    return sorted(g["game"] for g in games if g["pregame"] and g["event_id"] not in done
                  and cc.minutes(timestamp(g["commence_time"]), now) < cc.MIN)


class Runner:
    def __init__(self, target, deadline, bundles, repo, *, clock=now_utc, sleep=time.sleep,
                 schedule=cc.read_schedule, capture=cc.capture, publish=None, refresh=None,
                 log=lambda msg: print(msg, file=sys.stderr)):
        self.target, self.deadline, self.bundles, self.repo = target, deadline, Path(bundles), Path(repo)
        self.clock, self.sleep, self.schedule, self.capture = clock, sleep, schedule, capture
        self.publish = publish or (lambda bundle: True)
        self.refresh = refresh or (lambda: None)
        self.log = log
        self.paid = set()          # events with a paid request in this run
        self.unpaid = {}           # event -> unpaid attempts in this run
        self.last_try = {}         # tip -> time of last capture call
        self.unpublished = []
        self.bundle_count = 0
        self.failures = 0
        self.summary = {"date": target, "captures": [], "missed_games": [], "result": None}

    def done(self):
        receipts = self.repo / cc.RECEIPTS
        exhausted = {e for e, n in self.unpaid.items() if n >= UNPAID_RETRIES}
        return self.paid | exhausted | cc.paid_events(receipts, self.target)

    def wait_until(self, when):
        """Sleep toward `when`, but never longer than POLL, so plans are refreshed."""
        gap = (when - self.clock()).total_seconds()
        if gap > 0:
            self.sleep(min(gap, POLL * 60))

    def step(self):
        """One planning pass; returns a final result string or None to continue."""
        now = self.clock()
        try:
            games = cc.schedule_games(self.schedule(self.target), now, self.target)
            self.failures = 0
        except Exception as exc:   # ESPN outage: keep trying until the deadline
            self.failures += 1
            self.log("Schedule read failed (%s), attempt %d" % (type(exc).__name__, self.failures))
            if now > self.deadline:
                return "SCHEDULE_UNAVAILABLE"
            self.sleep(60)
            return None
        done = self.done()
        tips = pending_tips(games, now, done)
        self.summary["missed_games"] = missed_games(games, now, done)
        if not tips:
            return "COMPLETE"
        tip = tips[0]
        start = tip - timedelta(minutes=cc.TARGET)
        if start > self.deadline:
            # Use this runner's whole window before handing over, or relays
            # would chain back-to-back without ever reaching the tip.
            if now < self.deadline:
                self.wait_until(self.deadline)
                return None
            return "RELAY"
        if now < start:
            self.wait_until(start)
            return None
        last = self.last_try.get(tip)
        if last and now - last < timedelta(minutes=RETRY_GAP):
            self.wait_until(last + timedelta(minutes=RETRY_GAP))
            return None
        self.last_try[tip] = now
        events = [g["event_id"] for g in games if g["pregame"] and g["event_id"] not in done
                  and timestamp(g["commence_time"]) == tip]
        return self.capture_tip(tip, done, events)

    def capture_tip(self, tip, done, events=()):
        try:
            # Receipts published by any other run must be visible before paying.
            self.refresh()
            done = done | self.done()
            games, rows, status = self.capture(self.target, tip.isoformat(),
                                               self.repo / "data/history/nba_prop_closing_snapshots.jsonl",
                                               receipts=self.repo / cc.RECEIPTS, skip=done)
        except Exception as exc:
            # We cannot tell whether a paid request went out before the failure,
            # so these games are given up rather than risk paying twice.
            self.log("Capture call failed (%s); giving up %d game(s) at %s"
                     % (type(exc).__name__, len(events), tip.isoformat()))
            for event in events:
                self.unpaid[event] = UNPAID_RETRIES
            self.summary["captures"].append({"tip": tip.isoformat(), "error": type(exc).__name__})
            return None
        for attempt in status.get("attempts", []):
            event = str(attempt.get("schedule_event_id"))
            if attempt.get("status") in cc.PAID_STATUSES:
                self.paid.add(event)
            elif attempt.get("status") not in {"ALREADY_PUBLISHED", "ALREADY_REQUESTED"}:
                self.unpaid[event] = self.unpaid.get(event, 0) + 1
        paid_now = [a for a in status.get("attempts", []) if a.get("status") in cc.PAID_STATUSES]
        self.summary["captures"].append({
            "tip": tip.isoformat(), "at": status.get("started_at_utc"),
            "statuses": [a.get("status") for a in status.get("attempts", [])], "rows": len(rows)})
        if paid_now:
            # Only a run that spent credits produces evidence worth a receipt.
            self.bundle_count += 1
            key = "slate-%s-%d" % ("".join(c for c in tip.isoformat() if c.isdigit())[:12],
                                   self.bundle_count)
            bundle = self.bundles / key
            cc.write_bundle(bundle, self.target, os.environ.get("RUN_KEY_PREFIX", "local") + "-" + key,
                            games, rows, status)
            if not self.publish(bundle):
                self.unpublished.append(bundle)
        if status.get("halted_http_status"):
            self.log("Provider halted with HTTP %s; no further paid requests" % status["halted_http_status"])
            return "HALTED"
        return None

    def run(self):
        result = None
        while result is None:
            result = self.step()
        for bundle in list(self.unpublished):
            if self.publish(bundle):
                self.unpublished.remove(bundle)
        self.summary["result"] = result
        self.summary["unpublished_bundles"] = [str(b) for b in self.unpublished]
        return result


def git(repo, *args, check=True):
    # stdout goes to stderr: the workflow reads this process's outputs from a file.
    return subprocess.run(["git", *args], cwd=repo, check=check, stdout=sys.stderr)


def clean_env():
    env = dict(os.environ)
    env.pop("ODDS_API_KEY", None)   # publication never needs the paid key
    return env


def publish_to_main(repo, bundle):
    """Replay one bundle onto the newest main and push; retry from scratch on a race.

    Replaying is idempotent (immutable archives, ledger de-duplication), so a lost
    push race simply rebuilds the same evidence on the newer main.
    """
    repo, env = Path(repo), clean_env()
    try:
        pushed = push_evidence(repo, bundle, env)
    except subprocess.CalledProcessError as exc:
        print("Publication of %s failed: %s" % (bundle, exc), file=sys.stderr)
        return False
    if pushed:
        reconcile_on_main(repo, env)
    return pushed


def refresh_main(repo):
    try:
        git(repo, "fetch", "-q", "origin", "main")
        git(repo, "reset", "-q", "--hard", "origin/main")
    except subprocess.CalledProcessError as exc:
        print("Could not refresh main: %s" % exc, file=sys.stderr)


def push_evidence(repo, bundle, env):
    for attempt in range(1, PUBLISH_RETRIES + 1):
        git(repo, "fetch", "-q", "origin", "main")
        git(repo, "reset", "-q", "--hard", "origin/main")
        subprocess.run([sys.executable, "publish_closing_bundle.py", "--bundle", str(Path(bundle).resolve())],
                       cwd=repo, check=True, env=env, stdout=sys.stderr)
        git(repo, "add", "data/raw/closing_captures", "data/tracking/closing_receipts",
            "data/tracking/closing_schedule", "data/history/nba_prop_closing_snapshots.jsonl",
            "data/tracking/closing_market_status.json")
        if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=repo).returncode == 0:
            break
        git(repo, "commit", "-q", "-m", "NBA verified closing capture evidence")
        if git(repo, "push", "-q", "origin", "HEAD:main", check=False).returncode == 0:
            break
        if attempt == PUBLISH_RETRIES:
            return False
        time.sleep(10 * attempt)
    return True


def reconcile_on_main(repo, env):
    """Best effort: derived reports are rebuilt on the newest main; a failure is not fatal."""
    for attempt in range(1, PUBLISH_RETRIES + 1):
        try:
            git(repo, "fetch", "-q", "origin", "main")
            git(repo, "reset", "-q", "--hard", "origin/main")
            for cmd in (["clv_reconciler.py"], ["nba_v1_readiness.py"]):
                subprocess.run([sys.executable, *cmd], cwd=repo, check=True, env=env,
                               stdout=sys.stderr)
            target = subprocess.run([sys.executable, "active_slate_date.py"], cwd=repo, check=True,
                                    env=env, capture_output=True, text=True).stdout.strip()
            subprocess.run([sys.executable, "build_dashboard.py"], cwd=repo, check=True,
                           env={**env, "TARGET": target}, stdout=sys.stderr)
            git(repo, "add", "--", ":(glob)data/tracking/nba_prop_clv*",
                "data/tracking/nba_v1_readiness.json", "docs/index.html")
            if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=repo).returncode == 0:
                return
            git(repo, "commit", "-q", "-m", "Reconcile NBA exact-book closing evidence")
            if git(repo, "push", "-q", "origin", "HEAD:main", check=False).returncode == 0:
                return
        except subprocess.CalledProcessError as exc:
            print("Derived reconcile attempt %d failed: %s" % (attempt, exc), file=sys.stderr)
        time.sleep(10 * attempt)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default="")
    parser.add_argument("--repo", type=Path, required=True,
                        help="Checkout of main used for receipts and publication")
    parser.add_argument("--bundles", type=Path, required=True)
    parser.add_argument("--deadline-minutes", type=float, default=320,
                        help="Plan no capture that starts later than this after launch")
    parser.add_argument("--summary", type=Path, default=None)
    parser.add_argument("--no-publish", action="store_true")
    parser.add_argument("--github-output", type=Path, default=None,
                        help="Append key=value results here (stdout is free for logs)")
    args = parser.parse_args()

    def output(**values):
        lines = "".join("%s=%s\n" % kv for kv in values.items())
        print(lines, end="", file=sys.stderr)
        if args.github_output:
            with args.github_output.open("a") as fh:
                fh.write(lines)

    from active_slate_date import resolve_target_date, in_season
    target = resolve_target_date(args.date)
    if target != resolve_target_date() or not in_season(target):
        output(result="SKIPPED", date=target, unpublished=0)
        return
    deadline = now_utc() + timedelta(minutes=args.deadline_minutes)
    publish = None if args.no_publish else (lambda bundle: publish_to_main(args.repo, bundle))
    refresh = None if args.no_publish else (lambda: refresh_main(args.repo))
    runner = Runner(target, deadline, args.bundles, args.repo, publish=publish, refresh=refresh)
    result = runner.run()
    text = json.dumps(runner.summary, indent=2)
    print(text, file=sys.stderr)
    if args.summary:
        args.summary.parent.mkdir(parents=True, exist_ok=True)
        args.summary.write_text(text + "\n")
    output(result=result, date=target, unpublished=len(runner.unpublished))


if __name__ == "__main__":
    main()
