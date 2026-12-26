import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import closing_capture as capture
import closing_market
import clv_reconciler
import publish_closing_bundle
from nba_v1_readiness import verified_clv_for_family
from forward_ledger import EVIDENCE_EPOCH
from scrape_sportsbook_props import COLUMNS, add_no_vig

DATE = "2026-12-12"
NOW = datetime(2026, 12, 13, 0, 12, tzinfo=timezone.utc)
TIP = NOW + timedelta(minutes=18)
PROVIDER_TIP = TIP + timedelta(minutes=10)
HOME = "Philadelphia 76ers"
AWAY = "Orlando Magic"


def scoreboard(tip=TIP, state="pre", status="STATUS_SCHEDULED"):
    return {"events": [{"id": "123", "date": tip.isoformat(), "competitions": [{
        "status": {"type": {"state": state, "name": status}},
        "competitors": [
            {"homeAway": "home", "team": {"displayName": HOME}},
            {"homeAway": "away", "team": {"displayName": AWAY}},
        ]}]}]}


def provider(tip=PROVIDER_TIP):
    return {"id": "provider-123", "commence_time": tip.isoformat(),
            "home_team": HOME, "away_team": AWAY,
            "bookmakers": [{"key": "draftkings", "title": "DraftKings", "markets": [{
                "key": "player_points", "last_update": (NOW-timedelta(seconds=30)).isoformat(),
                "outcomes": [{"name": "Over", "description": "Test Player", "point": 18.5, "price": -110},
                             {"name": "Under", "description": "Test Player", "point": 18.5, "price": -110}]
            }]}]}


def game():
    return capture.schedule_games(scoreboard(), NOW, DATE)[0]


def quote_rows():
    from scrape_sportsbook_props import parse_event
    return parse_event(provider(), DATE)


def accepted():
    rows, _ = capture.accepted_rows(quote_rows(), game(), provider(), NOW,
                                    NOW+timedelta(seconds=5))
    return add_no_vig(pd.DataFrame(rows, columns=COLUMNS+capture.EXTRA_COLUMNS))


class ClosingCaptureTests(unittest.TestCase):
    def test_schedule_window_and_duplicate_identity(self):
        for board in (scoreboard(state="in"), scoreboard(status="STATUS_POSTPONED"),
                      scoreboard(tip=NOW+timedelta(minutes=7)),
                      scoreboard(tip=NOW+timedelta(minutes=26))):
            self.assertEqual(capture.selected(capture.schedule_games(board, NOW, DATE)), [])
        self.assertEqual(len(capture.selected(capture.schedule_games(scoreboard(), NOW, DATE))), 1)
        duplicate = scoreboard()
        duplicate["events"] *= 2
        self.assertEqual(capture.selected(capture.schedule_games(duplicate, NOW, DATE)), [])

    def test_provider_match_is_unique_and_same_slate(self):
        self.assertEqual(capture.match_event(game(), [provider()], DATE)["id"], "provider-123")
        for events in ([provider(), provider()], [provider(TIP+timedelta(minutes=31))],
                       [{**provider(), "home_team": AWAY, "away_team": HOME}]):
            self.assertIsNone(capture.match_event(game(), events, DATE))

    def test_december_12_later_provider_tip_cannot_extend_window(self):
        late = TIP + timedelta(minutes=5)
        rows, rejected = capture.accepted_rows(quote_rows(), game(), provider(), late, late)
        self.assertEqual(rows, [])
        self.assertEqual(rejected["OUTSIDE_WINDOW"], 2)
        good = accepted()
        self.assertEqual(len(good), 2)
        self.assertEqual(good.iloc[0]["commence_time"], TIP.isoformat())
        self.assertEqual(good.iloc[0]["provider_commence_time"], PROVIDER_TIP.isoformat())
        self.assertEqual(good.iloc[0]["schedule_verified_at_utc"], (NOW+timedelta(seconds=5)).isoformat())

    def test_rejects_stale_unpaired_and_duplicate_quotes(self):
        rows = quote_rows()
        for bad in ([rows[0]], rows+[rows[0]],
                    [{**r, "last_update": (NOW-timedelta(minutes=31)).isoformat()} for r in rows],
                    [{**r, "price": 0} for r in rows]):
            accepted_rows, _ = capture.accepted_rows(bad, game(), provider(), NOW, NOW)
            self.assertEqual(accepted_rows, [])

    def test_wait_is_bounded_and_rechecks_time(self):
        current = [NOW-timedelta(minutes=60)]
        def sleep(seconds):
            current[0] += timedelta(seconds=seconds)
        self.assertTrue(capture.wait_for_tip(TIP.isoformat(), lambda: current[0], sleep))
        self.assertEqual(current[0], NOW)
        self.assertFalse(capture.wait_for_tip(TIP.isoformat(), lambda: TIP-timedelta(minutes=7), sleep))
        self.assertFalse(capture.wait_for_tip(TIP.isoformat(), lambda: TIP-timedelta(minutes=109), sleep))

    def test_mock_capture_no_credit_for_missing_or_started_games(self):
        with tempfile.TemporaryDirectory() as tmp, patch("scrape_sportsbook_props.API_KEY", "test"):
            ledger = Path(tmp)/"ledger.jsonl"
            with patch("scrape_sportsbook_props.fetch_event_props") as fetch:
                _, rows, receipt = capture.capture(DATE, "", ledger, clock=lambda: NOW,
                    schedule=lambda _: scoreboard(state="in"), discover=lambda *_: [provider()])
                self.assertEqual(rows, [])
                fetch.assert_not_called()
                _, rows, receipt = capture.capture(DATE, "", ledger, clock=lambda: NOW,
                    schedule=lambda _: scoreboard(), discover=lambda *_: [])
                self.assertEqual(receipt["attempts"][0]["status"], "NO_UNIQUE_PROVIDER_EVENT")
                fetch.assert_not_called()

    def test_mock_capture_rejects_game_started_after_request(self):
        boards = iter([scoreboard(), scoreboard(), scoreboard(), scoreboard(state="in")])
        with tempfile.TemporaryDirectory() as tmp, patch("scrape_sportsbook_props.API_KEY", "test"):
            _, rows, receipt = capture.capture(DATE, "", Path(tmp)/"ledger.jsonl",
                clock=lambda: NOW, schedule=lambda _: next(boards),
                discover=lambda *_: [provider()], fetch=lambda *_: provider(), claim=lambda event: "a" * 32)
            self.assertEqual(rows, [])
            self.assertEqual(receipt["attempts"][0]["status"], "SCHEDULE_CHANGED_OR_LATE_AFTER_REQUEST")

    def test_mock_capture_success_and_skip_already_published(self):
        with tempfile.TemporaryDirectory() as tmp, patch("scrape_sportsbook_props.API_KEY", "test"):
            ledger = Path(tmp)/"ledger.jsonl"
            _, rows, receipt = capture.capture(DATE, "", ledger, clock=lambda: NOW,
                schedule=lambda _: scoreboard(), discover=lambda *_: [provider()], fetch=lambda *_: provider(), claim=lambda event: "a" * 32)
            self.assertEqual(receipt["captured_games"], 1)
            df = add_no_vig(pd.DataFrame(rows, columns=COLUMNS+capture.EXTRA_COLUMNS))
            closing_market.append_verified(df, DATE, ledger)
            with patch("scrape_sportsbook_props.fetch_event_props") as fetch:
                _, rows, receipt = capture.capture(DATE, "", ledger, clock=lambda: NOW,
                    schedule=lambda _: scoreboard(), discover=lambda *_: [provider()])
                self.assertEqual(receipt["attempts"][0]["status"], "ALREADY_PUBLISHED")
                self.assertEqual(rows, [])
                fetch.assert_not_called()


class ClosingEvidenceTests(unittest.TestCase):
    def test_append_is_idempotent_and_does_not_synthesize_timestamps(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"ledger.jsonl"
            df = accepted()
            rows, new, rejected = closing_market.append_verified(df, DATE, path)
            self.assertEqual((len(rows), len(new), rejected), (2, 2, 0))
            original = path.read_bytes()
            self.assertEqual(len(closing_market.append_verified(df, DATE, path)[1]), 0)
            for bad in (df.assign(scraped_at=None), df.assign(schedule_verified_at_utc=None),
                        df.assign(commence_time=PROVIDER_TIP.isoformat()), df.iloc[:1]):
                self.assertEqual(len(closing_market.append_verified(bad, DATE, path)[1]), 0)
            self.assertEqual(path.read_bytes(), original)

    def test_strict_match_and_legacy_separation(self):
        close = closing_market.verified_row(accepted().iloc[0].to_dict(), DATE)
        entry = (NOW-timedelta(minutes=20)).isoformat()
        self.assertEqual(clv_reconciler.select_close([close], entry), close)
        invalid = {**close, "schedule_commence_time": (TIP-timedelta(minutes=10)).isoformat()}
        self.assertEqual(clv_reconciler.close_rejection_reason(invalid, entry), "INVALID_DUAL_SOURCE_CUTOFF")
        legacy = {**close, "capture_policy": None, "minutes_to_tip": 5}
        self.assertEqual(clv_reconciler.select_close([legacy, close], entry), close)
        ambiguous = {**close, "line": close["line"]+1}
        result, reason, _ = clv_reconciler.select_close_detail([close, ambiguous], entry)
        self.assertIsNone(result)
        self.assertEqual(reason, "AMBIGUOUS_LATEST_CLOSE")

    def test_promotion_uses_verified_matches_and_full_denominator(self):
        rows = [
            {"model_family_id": "f", "close_capture_policy": capture.POLICY,
             "close_matched": True, "line_clv": 1.0, "beat_close": True, "sportsbook_key": "draftkings"},
            {"model_family_id": "f", "close_capture_policy": "LEGACY_PROVIDER_TIP_ONLY",
             "close_matched": True, "line_clv": 2.0, "beat_close": True, "sportsbook_key": "fanduel"},
        ]
        report = {"evidence_epoch": EVIDENCE_EPOCH, "date_filter": None,
                  "verified_capture_policy": capture.POLICY,
                  "verified_by_model_family": clv_reconciler.verified_family_summary(rows)}
        result = verified_clv_for_family(report, "f")
        self.assertEqual(result["matched_closes"], 1)
        self.assertEqual(result["entries"], 2)
        self.assertEqual(result["by_sportsbook"]["fanduel"]["matched_closes"], 0)
        self.assertEqual(verified_clv_for_family({**report, "date_filter": DATE}, "f"), {})
        self.assertEqual(verified_clv_for_family({"evidence_epoch": EVIDENCE_EPOCH}, "f"), {})

    def test_recovery_archives_immutable_files_and_preserves_newer_schedule(self):
        with tempfile.TemporaryDirectory() as tmp, patch("scrape_sportsbook_props.API_KEY", "test"):
            root = Path(tmp)
            games, rows, status = capture.capture(DATE, "", root/"unused.jsonl",
                clock=lambda: NOW, schedule=lambda _: scoreboard(),
                discover=lambda *_: [provider()], fetch=lambda *_: provider(), claim=lambda event: "a" * 32)
            bundle = root/"bundle"
            capture.write_bundle(bundle, DATE, "1-1-immediate", games, rows, status)
            with patch("publish_closing_bundle.subprocess.run") as run:
                self.assertEqual(publish_closing_bundle.publish_bundle(bundle, root), DATE)
                archived = root/"data/raw/closing_captures"/DATE/"1-1-immediate.csv"
                original = archived.read_bytes()
                latest = root/"data/tracking/closing_schedule"/(DATE+".json")
                newer = {"date": DATE, "generated_at_utc": TIP.isoformat(), "games": []}
                latest.write_text(json.dumps(newer))
                publish_closing_bundle.publish_bundle(bundle, root)
                self.assertEqual(archived.read_bytes(), original)
                self.assertEqual(json.loads(latest.read_text()), newer)
                self.assertEqual(run.call_count, 2)
            bad = bundle/"tracking/closing_receipts"/DATE/"1-1-immediate.json"
            data = json.loads(bad.read_text())
            data["rows"] += 1
            bad.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                publish_closing_bundle.publish_bundle(bundle, root)


if __name__ == "__main__":
    unittest.main()

