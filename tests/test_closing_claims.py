"""Offline tests: real disposable Git remotes, mocked provider and clocks."""
import json
import shutil
import subprocess
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import closing_capture as cc
import closing_claims as claims
import closing_slate as slate
from test_closing_capture_verified import DATE, NOW, TIP, provider, scoreboard
from test_closing_slate import Clock


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout


class DurableClaimsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        git(self.root, "init", "--bare", "--initial-branch=main", "remote.git")
        self.remote = self.root / "remote.git"
        self.a = self.clone("a")
        (self.a / "seed").write_text("test")
        git(self.a, "add", "seed")
        git(self.a, "commit", "-m", "seed")
        git(self.a, "push", "origin", "main")
        self.b = self.clone("b")

    def clone(self, name):
        git(self.root, "clone", str(self.remote), name)
        repo = self.root / name
        git(repo, "config", "user.name", "Offline test")
        git(repo, "config", "user.email", "offline@example.invalid")
        return repo

    def receipt(self, repo, event, token, status="NO_QUOTES_RETURNED", halt=None):
        claims.refresh_main(repo)
        path = repo / cc.RECEIPTS / DATE / "fixture.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {"date": DATE, "capture_policy": cc.POLICY, "attempts": [
            {"schedule_event_id": event, "claim_token": token, "status": status}]}
        if halt:
            record["halted_http_status"] = halt
        path.write_text(json.dumps(record))
        git(repo, "add", str(path.relative_to(repo)))
        git(repo, "commit", "-m", "Test receipt")
        git(repo, "push", "origin", "HEAD:main")

    def test_fresh_runner_blocks_until_receipt_is_recovered(self):
        first, second = claims.ClaimStore(self.a, DATE), claims.ClaimStore(self.b, DATE)
        token = first.authorize("123")
        self.assertIsNone(first.authorize("123"))
        with self.assertRaises(claims.ClaimBlocked):
            second.authorize("123")
        with self.assertRaises(claims.ClaimBlocked):
            second.authorize("456")
        self.receipt(self.a, "123", token)
        self.assertIsNone(second.authorize("123"))
        self.assertIsNotNone(second.authorize("456"))

    def test_same_batch_may_claim_different_games(self):
        store = claims.ClaimStore(self.a, DATE)
        self.assertEqual(store.authorize("123"), store.authorize("456"))
        self.assertIsNone(store.authorize("123"))

    def test_wrong_token_does_not_resolve_claim(self):
        store = claims.ClaimStore(self.a, DATE)
        store.authorize("123")
        self.receipt(self.a, "123", "0" * 32)
        with self.assertRaises(claims.ClaimBlocked):
            claims.ClaimStore(self.b, DATE).authorize("456")

    def test_no_request_terminal_is_not_paid_and_does_not_reauthorize_event(self):
        store = claims.ClaimStore(self.a, DATE)
        token = store.authorize("123")
        self.receipt(self.a, "123", token, "CLAIMED_NO_REQUEST_LATE")
        other = claims.ClaimStore(self.b, DATE)
        self.assertIsNone(other.authorize("123"))
        self.assertEqual(cc.paid_events(self.b / cc.RECEIPTS, DATE), set())
        self.assertIsNotNone(other.authorize("456"))

    def test_provider_halt_persists_across_runners(self):
        store = claims.ClaimStore(self.a, DATE)
        token = store.authorize("123")
        self.receipt(self.a, "123", token, "QUOTE_REQUEST_FAILED", halt=429)
        with self.assertRaisesRegex(claims.ClaimBlocked, "Provider halt"):
            claims.ClaimStore(self.b, DATE).authorize("456")

    def test_nonfastforward_claim_is_never_permission(self):
        store = claims.ClaimStore(self.a, DATE)
        other = claims.ClaimStore(self.b, DATE)
        real_git = claims.git
        def race(repo, *args):
            if Path(repo) == self.a and args[0] == "push":
                other.authorize("456")
            return real_git(repo, *args)
        with patch("closing_claims.git", side_effect=race):
            with self.assertRaises(subprocess.CalledProcessError):
                store.authorize("123")
        self.assertEqual(store.owned, set())
        with self.assertRaises(claims.ClaimBlocked):
            claims.ClaimStore(self.a, DATE).authorize("123")

    def test_lost_ack_after_push_never_sends_request(self):
        store = claims.ClaimStore(self.a, DATE)
        real_git = claims.git
        def lost_ack(repo, *args):
            real_git(repo, *args)
            if args[0] == "push":
                raise OSError("connection lost after push")
        with patch("closing_claims.git", side_effect=lost_ack):
            status, fetched = self.capture(store.authorize)
        self.assertEqual(fetched, [])
        self.assertEqual(status["attempts"][0]["status"], "CLAIM_BLOCKED")
        with self.assertRaises(claims.ClaimBlocked):
            claims.ClaimStore(self.b, DATE).authorize("123")

    def test_stale_fetch_failure_never_sends_request(self):
        store = claims.ClaimStore(self.a, DATE)
        with patch("closing_claims.refresh_main", side_effect=OSError("fetch failed")):
            status, fetched = self.capture(store.authorize)
        self.assertEqual(fetched, [])
        self.assertEqual(status["attempts"][0]["status"], "CLAIM_BLOCKED")

    def test_missing_guard_never_sends_request(self):
        status, fetched = self.capture(None)
        self.assertEqual(fetched, [])
        self.assertEqual(status["attempts"][0]["status"], "CLAIM_BLOCKED")

    def test_claim_round_trip_crosses_cutoff(self):
        store = claims.ClaimStore(self.a, DATE)
        clock = Clock(NOW)
        def claim(event):
            token = store.authorize(event)
            clock.sleep(11 * 60)
            return token
        status, fetched = self.capture(claim, clock=clock)
        self.assertEqual(fetched, [])
        attempt = status["attempts"][0]
        self.assertEqual(attempt["status"], "CLAIMED_NO_REQUEST_LATE")
        self.assertEqual(attempt["claim_token"], store.token)

    def test_restart_during_unpublished_capture_cannot_pay_twice(self):
        first = claims.ClaimStore(self.a, DATE)
        clock = Clock(NOW)
        requests = []
        def capture(*args, **kwargs):
            return cc.capture(*args, **kwargs, clock=clock, schedule=lambda _: scoreboard(),
                              discover=lambda *_: [provider()],
                              fetch=lambda *a: requests.append(a[0]) or provider())
        def runner(repo, store, name):
            return slate.Runner(DATE, NOW + timedelta(hours=1), self.root / name, repo,
                                clock=clock, sleep=clock.sleep, schedule=lambda _: scoreboard(),
                                capture=capture, claims=store, publish=lambda _: False)
        with patch("scrape_sportsbook_props.API_KEY", "test"):
            self.assertEqual(runner(self.a, first, "first").run(), "UNPUBLISHED")
            self.assertEqual(runner(self.b, claims.ClaimStore(self.b, DATE), "second").run(), "CLAIM_BLOCKED")
        self.assertEqual(len(requests), 1)

    def test_real_bundle_publication_and_second_runner(self):
        # Publish actual evidence via the real publisher in a disposable repo;
        # no derived dashboard/report runs and no provider network calls.
        source = Path(__file__).resolve().parents[1]
        for file in ("publish_closing_bundle.py", "closing_market.py", "closing_capture.py",
                     "active_slate_date.py", "final_availability.py", "game_markets.py", "teams.py"):
            shutil.copy(source / file, self.a / file)
        git(self.a, "add", "*.py")
        git(self.a, "commit", "-m", "Offline publisher")
        git(self.a, "push", "origin", "main")
        clock = Clock(NOW)
        requests = []
        def capture(*args, **kwargs):
            return cc.capture(*args, **kwargs, clock=clock, schedule=lambda _: scoreboard(),
                              discover=lambda *_: [provider()],
                              fetch=lambda *a: requests.append(a[0]) or provider())
        def runner(repo, name):
            return slate.Runner(DATE, NOW + timedelta(hours=1), self.root / name, repo,
                    clock=clock, sleep=clock.sleep, schedule=lambda _: scoreboard(),
                    capture=capture, claims=claims.ClaimStore(repo, DATE),
                    publish=lambda bundle: slate.push_evidence(repo, bundle, slate.clean_env()))
        with patch("scrape_sportsbook_props.API_KEY", "test"):
            self.assertEqual(runner(self.a, "first").run(), "COMPLETE")
            self.assertEqual(runner(self.b, "second").run(), "COMPLETE")
        self.assertEqual(len(requests), 1)
        self.assertEqual(len((self.b / claims.LEDGER).read_text().splitlines()), 2)
        self.assertEqual(cc.paid_events(self.b / cc.RECEIPTS, DATE), {"123"})

    def test_corrupt_receipt_blocks_payment(self):
        path = self.a / cc.RECEIPTS / DATE / "bad.json"
        path.parent.mkdir(parents=True)
        path.write_text("not json")
        git(self.a, "add", str(path.relative_to(self.a)))
        git(self.a, "commit", "-m", "Corrupt receipt")
        git(self.a, "push", "origin", "main")
        status, fetched = self.capture(claims.ClaimStore(self.b, DATE).authorize)
        self.assertEqual(fetched, [])
        self.assertEqual(status["attempts"][0]["status"], "CLAIM_BLOCKED")

    def capture(self, authorize, clock=lambda: NOW):
        fetched = []
        with patch("scrape_sportsbook_props.API_KEY", "test"):
            _, _, status = cc.capture(DATE, TIP.isoformat(), self.a / claims.LEDGER,
                clock=clock, schedule=lambda _: scoreboard(), discover=lambda *_: [provider()],
                fetch=lambda *a: fetched.append(a[0]) or provider(), claim=authorize,
                receipts=self.a / cc.RECEIPTS)
        return status, fetched
