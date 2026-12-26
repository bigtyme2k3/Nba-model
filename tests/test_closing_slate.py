import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


import closing_capture as cc
import closing_slate as slate

ROOT = Path(__file__).resolve().parents[1]
DATE = "2026-12-14"
START = datetime(2026, 12, 14, 22, 50, tzinfo=timezone.utc)   # pre-tip refresh finishes
T1 = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
T2 = datetime(2026, 12, 15, 1, 30, tzinfo=timezone.utc)
T3 = datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc)
TEAMS = [("Philadelphia 76ers", "Orlando Magic"), ("Boston Celtics", "Washington Wizards"),
         ("Chicago Bulls", "Miami Heat"), ("Houston Rockets", "New York Knicks"),
         ("Los Angeles Lakers", "New Orleans Pelicans")]


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        assert seconds > 0
        self.now += timedelta(seconds=seconds)


def board(games):
    """games: list of (event_id, tip, state, status_name)."""
    events = []
    for i, (eid, tip, state, name) in enumerate(games):
        home, away = TEAMS[i]
        events.append({"id": eid, "date": tip.isoformat(), "competitions": [{
            "status": {"type": {"state": state, "name": name}},
            "competitors": [{"homeAway": "home", "team": {"displayName": home}},
                            {"homeAway": "away", "team": {"displayName": away}}]}]})
    return {"events": events}


class FakeCapture:
    """Mimics closing_capture.capture: one paid request per eligible, unskipped game."""

    def __init__(self, clock, schedule, outcome=None):
        self.clock, self.schedule = clock, schedule
        self.outcome = outcome or (lambda game, n: "CAPTURED")
        self.requests = []   # (event_id, minutes to tip) per paid request
        self.calls = 0

    def __call__(self, target, tip, ledger, receipts=None, skip=()):
        self.calls += 1
        now = self.clock()
        games = cc.schedule_games(self.schedule(target), now, target)
        attempts, rows = [], []
        for game in cc.selected(games, tip):
            if game["event_id"] in set(skip) | cc.paid_events(receipts, target):
                attempts.append({"schedule_event_id": game["event_id"], "status": "ALREADY_REQUESTED"})
                continue
            status = self.outcome(game, self.calls)
            if status in cc.PAID_STATUSES:
                self.requests.append((game["event_id"], cc.minutes(cc.timestamp(game["commence_time"]), now)))
            attempts.append({"schedule_event_id": game["event_id"], "status": status, "game": game["game"],
                             "rows": 0, "provider_event_id": "p" + game["event_id"]})
        return games, rows, {"attempts": attempts, "started_at_utc": now.isoformat(),
                             "completed_at_utc": now.isoformat(), "rows": 0}


def runner(tmp, clock, schedule, capture, deadline_minutes=320, publish=None):
    return slate.Runner(DATE, START + timedelta(minutes=deadline_minutes), Path(tmp) / "bundles",
                        Path(tmp) / "repo", clock=clock, sleep=clock.sleep, schedule=schedule,
                        capture=capture, publish=publish, log=lambda *_: None)


class SlateRunnerTests(unittest.TestCase):
    def run_slate(self, games, **kw):
        clock = Clock(kw.pop("start", START))
        schedule = kw.pop("schedule", None) or (lambda target: board(games))
        fake = FakeCapture(clock, schedule, kw.pop("outcome", None))
        with tempfile.TemporaryDirectory() as tmp:
            r = runner(tmp, clock, schedule, fake, **kw)
            result = r.run()
            bundles = sorted(p.name for p in (Path(tmp) / "bundles").glob("*"))
        return result, fake, r, bundles

    def test_every_game_captured_once_at_t_minus_18(self):
        games = [("1", T1, "pre", "STATUS_SCHEDULED"), ("2", T1, "pre", "STATUS_SCHEDULED"),
                 ("3", T2, "pre", "STATUS_SCHEDULED"), ("4", T3, "pre", "STATUS_SCHEDULED")]
        result, fake, r, bundles = self.run_slate(games)
        self.assertEqual(result, "COMPLETE")
        self.assertEqual(sorted(e for e, _ in fake.requests), ["1", "2", "3", "4"])
        for _, mins in fake.requests:
            self.assertAlmostEqual(mins, 18, places=6)
        self.assertEqual(fake.calls, 3)          # one call per distinct tip
        self.assertEqual(len(bundles), 3)
        self.assertEqual(r.summary["missed_games"], [])

    def test_postponed_and_started_games_are_never_requested(self):
        games = [("1", T1, "post", "STATUS_POSTPONED"), ("2", T1, "in", "STATUS_IN_PROGRESS"),
                 ("3", T2, "pre", "STATUS_SCHEDULED")]
        result, fake, _, _ = self.run_slate(games)
        self.assertEqual(result, "COMPLETE")
        self.assertEqual([e for e, _ in fake.requests], ["3"])

    def test_delayed_tip_is_replanned(self):
        delayed = T1 + timedelta(minutes=45)
        clock_box = {}

        def schedule(target):
            # ESPN moves the tip 45 minutes later once we are 30 minutes out.
            now = clock_box["clock"]()
            tip = delayed if now >= T1 - timedelta(minutes=30) else T1
            return board([("1", tip, "pre", "STATUS_SCHEDULED")])

        clock = Clock(START)
        clock_box["clock"] = clock
        fake = FakeCapture(clock, schedule)
        with tempfile.TemporaryDirectory() as tmp:
            result = runner(tmp, clock, schedule, fake).run()
        self.assertEqual(result, "COMPLETE")
        self.assertEqual(len(fake.requests), 1)
        self.assertAlmostEqual(fake.requests[0][1], 18, places=6)
        self.assertEqual(clock.now, delayed - timedelta(minutes=18))

    def test_paid_failure_is_not_retried(self):
        games = [("1", T1, "pre", "STATUS_SCHEDULED")]
        result, fake, _, bundles = self.run_slate(games, outcome=lambda g, n: "NO_VALID_PAIRED_QUOTES")
        self.assertEqual(result, "COMPLETE")
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(len(bundles), 1)        # receipt still published

    def test_unpaid_skip_is_retried_a_bounded_number_of_times(self):
        games = [("1", T1, "pre", "STATUS_SCHEDULED")]
        outcome = lambda g, n: "NO_UNIQUE_PROVIDER_EVENT" if n == 1 else "CAPTURED"
        result, fake, _, _ = self.run_slate(games, outcome=outcome)
        self.assertEqual(result, "COMPLETE")
        self.assertEqual(fake.calls, 2)
        self.assertEqual(len(fake.requests), 1)
        self.assertAlmostEqual(fake.requests[0][1], 18 - slate.RETRY_GAP, places=6)

        result, fake, _, bundles = self.run_slate(games, outcome=lambda g, n: "NO_UNIQUE_PROVIDER_EVENT")
        self.assertEqual(result, "COMPLETE")
        self.assertEqual(fake.calls, slate.UNPAID_RETRIES)
        self.assertEqual(fake.requests, [])
        self.assertEqual(bundles, [])            # nothing paid, nothing to publish

    def test_late_start_captures_inside_window_and_reports_missed(self):
        games = [("1", T1, "pre", "STATUS_SCHEDULED"), ("2", T2, "pre", "STATUS_SCHEDULED")]
        start = T1 - timedelta(minutes=5)    # T1 window already closed
        result, fake, r, _ = self.run_slate(games, start=start)
        self.assertEqual(result, "COMPLETE")
        self.assertEqual([e for e, _ in fake.requests], ["2"])
        start = T1 - timedelta(minutes=12)   # inside the 8-25 window: capture now
        result, fake, _, _ = self.run_slate(games, start=start)
        self.assertEqual([e for e, _ in fake.requests], ["1", "2"])
        self.assertAlmostEqual(fake.requests[0][1], 12, places=6)

    def test_never_requests_after_tip(self):
        games = [("1", T1, "pre", "STATUS_SCHEDULED")]
        for offset in (7.9, 0, -3):
            result, fake, r, _ = self.run_slate(games, start=T1 - timedelta(minutes=offset))
            self.assertEqual(fake.requests, [])
            self.assertEqual(r.summary["missed_games"], ["Orlando Magic @ Philadelphia 76ers"])

    def test_relay_when_next_capture_is_past_deadline(self):
        games = [("1", T1, "pre", "STATUS_SCHEDULED"), ("2", T3, "pre", "STATUS_SCHEDULED")]
        clock = Clock(START)
        schedule = lambda target: board(games)
        fake = FakeCapture(clock, schedule)
        with tempfile.TemporaryDirectory() as tmp:
            result = runner(tmp, clock, schedule, fake, deadline_minutes=120).run()
        self.assertEqual(result, "RELAY")
        self.assertEqual([e for e, _ in fake.requests], ["1"])
        # The runner keeps its slot until its deadline instead of relaying at once.
        self.assertEqual(clock.now, START + timedelta(minutes=120))

    def test_early_trigger_waits_until_deadline_before_relay(self):
        games = [("1", T1, "pre", "STATUS_SCHEDULED")]
        clock = Clock(T1 - timedelta(hours=10))
        schedule = lambda target: board(games)
        fake = FakeCapture(clock, schedule)
        with tempfile.TemporaryDirectory() as tmp:
            r = slate.Runner(DATE, clock.now + timedelta(minutes=320), Path(tmp) / "b", Path(tmp) / "r",
                             clock=clock, sleep=clock.sleep, schedule=schedule, capture=fake,
                             log=lambda *_: None)
            self.assertEqual(r.run(), "RELAY")
        self.assertEqual(clock.now, T1 - timedelta(hours=10) + timedelta(minutes=320))
        self.assertEqual(fake.requests, [])

    def test_published_receipt_prevents_second_request(self):
        games = [("1", T1, "pre", "STATUS_SCHEDULED"), ("2", T1, "pre", "STATUS_SCHEDULED")]
        clock = Clock(START)
        schedule = lambda target: board(games)
        fake = FakeCapture(clock, schedule)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "repo" / cc.RECEIPTS / DATE
            folder.mkdir(parents=True)
            (folder / "earlier.json").write_text(json.dumps({
                "date": DATE, "capture_policy": cc.POLICY,
                "attempts": [{"schedule_event_id": "1", "status": "QUOTE_REQUEST_FAILED"}]}))
            result = runner(tmp, clock, schedule, fake).run()
        self.assertEqual(result, "COMPLETE")
        self.assertEqual([e for e, _ in fake.requests], ["2"])

    def test_provider_halt_stops_everything(self):
        games = [("1", T1, "pre", "STATUS_SCHEDULED"), ("2", T2, "pre", "STATUS_SCHEDULED")]
        clock = Clock(START)
        schedule = lambda target: board(games)
        fake = FakeCapture(clock, schedule)

        def halting(*args, **kw):
            games_, rows, status = fake(*args, **kw)
            status["halted_http_status"] = 429
            return games_, rows, status

        with tempfile.TemporaryDirectory() as tmp:
            result = runner(tmp, clock, schedule, halting).run()
        self.assertEqual(result, "HALTED")
        self.assertEqual([e for e, _ in fake.requests], ["1"])

    def test_capture_exception_stops_whole_runner(self):
        games = [("1", T1, "pre", "STATUS_SCHEDULED"), ("2", T2, "pre", "STATUS_SCHEDULED")]
        clock = Clock(START)
        schedule = lambda target: board(games)
        fake = FakeCapture(clock, schedule)
        calls = []

        def flaky(*args, **kw):
            calls.append(clock())
            if len(calls) == 1:
                raise ValueError("malformed odds payload")
            return fake(*args, **kw)

        with tempfile.TemporaryDirectory() as tmp:
            result = runner(tmp, clock, schedule, flaky).run()
        self.assertEqual(result, "CAPTURE_UNCERTAIN")
        self.assertEqual(len(calls), 1)
        self.assertEqual(fake.requests, [])

    def test_schedule_outage_waits_and_recovers(self):
        games = [("1", T1, "pre", "STATUS_SCHEDULED")]
        clock = Clock(START)
        reads = []

        def schedule(target):
            reads.append(clock())
            if len(reads) <= 3:
                raise OSError("espn down")
            return board(games)

        fake = FakeCapture(clock, schedule)
        with tempfile.TemporaryDirectory() as tmp:
            result = runner(tmp, clock, schedule, fake).run()
        self.assertEqual(result, "COMPLETE")
        self.assertEqual(len(fake.requests), 1)

    def test_failed_publication_is_retried_at_end(self):
        games = [("1", T1, "pre", "STATUS_SCHEDULED"), ("2", T2, "pre", "STATUS_SCHEDULED")]
        attempts = []

        def publish(bundle):
            attempts.append(bundle.name)
            return len(attempts) != 1      # first publication fails once

        result, fake, r, bundles = self.run_slate(games, publish=publish)
        self.assertEqual(result, "UNPUBLISHED")
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0], attempts[1])
        self.assertEqual([e for e, _ in fake.requests], ["1"])
        self.assertEqual(r.summary["unpublished_bundles"], [])

    def test_bundle_names_are_unique_per_capture(self):
        games = [("1", T1, "pre", "STATUS_SCHEDULED"), ("2", T1, "pre", "STATUS_SCHEDULED")]
        # Game 2 is paid only on the retry: two paid captures at one tip time.
        outcome = lambda g, n: "CAPTURED" if g["event_id"] == "1" or n > 1 else "NO_UNIQUE_PROVIDER_EVENT"
        result, fake, _, bundles = self.run_slate(games, outcome=outcome)
        self.assertEqual(sorted(e for e, _ in fake.requests), ["1", "2"])
        self.assertEqual(len(bundles), 2)
        self.assertEqual(len(set(bundles)), 2)


class PaidEventsTests(unittest.TestCase):
    def test_reads_only_paid_statuses_for_the_slate(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / DATE
            folder.mkdir()
            (folder / "a.json").write_text(json.dumps({"date": DATE, "capture_policy": cc.POLICY, "attempts": [
                {"schedule_event_id": "1", "status": "CAPTURED"},
                {"schedule_event_id": "2", "status": "NO_UNIQUE_PROVIDER_EVENT"},
                {"schedule_event_id": "3", "status": "QUOTE_REQUEST_FAILED"}]}))
            (folder / "b.json").write_text(json.dumps({"date": DATE, "capture_policy": "OTHER", "attempts": [
                {"schedule_event_id": "4", "status": "CAPTURED"}]}))
            (folder / "c.json").write_text("not json")
            self.assertEqual(cc.paid_events(tmp, DATE), {"1", "3"})
            self.assertEqual(cc.paid_events(tmp, "2026-12-13"), set())

    def test_real_capture_skips_already_requested_event(self):
        from unittest.mock import patch
        try:
            import test_closing_capture_verified as fx
        except ImportError:
            from tests import test_closing_capture_verified as fx
        fetched = []
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / fx.DATE
            folder.mkdir()
            (folder / "x.json").write_text(json.dumps({"date": fx.DATE, "capture_policy": cc.POLICY,
                "attempts": [{"schedule_event_id": "123", "status": "NO_VALID_PAIRED_QUOTES"}]}))
            with patch("scrape_sportsbook_props.API_KEY", "dummy"):
                _, rows, status = cc.capture(
                    fx.DATE, fx.TIP.isoformat(), Path(tmp) / "ledger.jsonl", clock=lambda: fx.NOW,
                    schedule=lambda target: fx.scoreboard(), discover=lambda key, st: [fx.provider()],
                    fetch=lambda event, st: fetched.append(event) or fx.provider(), receipts=tmp)
        self.assertEqual([a["status"] for a in status["attempts"]], ["ALREADY_REQUESTED"])
        self.assertEqual(rows, [])
        self.assertEqual(fetched, [])


class WorkflowTests(unittest.TestCase):
    """Text checks: PyYAML is not a project dependency."""

    def setUp(self):
        self.text = (ROOT / ".github/workflows/closing_market.yml").read_text()
        self.head = self.text.split("\njobs:")[0]

    def job(self, name):
        part = self.text.split("\n  " + name + ":\n", 1)[1]
        return part[:part.find("\n    steps:")]

    def test_single_automatic_trigger(self):
        self.assertNotIn("schedule:", self.head)
        self.assertNotIn("cron:", self.text)
        self.assertIn('workflow_run:\n    workflows: ["NBA V1 Pre-Tip Refresh"]', self.head)
        self.assertIn("branches: [main]", self.head)
        self.assertFalse((ROOT / ".github/workflows/closing_market_followup.yml").exists())

    def test_single_paid_job_and_offline_recovery(self):
        self.assertNotIn("\n  wait:\n", self.text)
        self.assertNotIn("\n  capture:\n", self.text)
        self.assertEqual(self.text.count("secrets.ODDS_API_KEY"), 1)
        self.assertIn("github.event_name == 'workflow_dispatch'", self.job("slate"))
        self.assertIn("github.event_name == 'push'", self.job("slate"))
        self.assertIn("needs: [recover]", self.job("publish"))
        self.assertNotIn("closing_capture.py capture", self.text)
        self.assertIn("steps.run.outputs.unpublished == '0'", self.text)

    def test_slate_job_is_serialized_and_bounded(self):
        job = self.job("slate")
        self.assertIn("group: nba-closing-slate", job)
        self.assertIn("cancel-in-progress: false", job)
        minutes = int(job.split("timeout-minutes:")[1].split()[0])
        self.assertLessEqual(minutes, 355)
        deadline = float(self.text.split("--deadline-minutes")[1].split()[0])
        self.assertLessEqual(deadline + 25, minutes)
