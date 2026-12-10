import unittest
from unittest.mock import patch
from types import SimpleNamespace
from datetime import datetime, timezone
import sys

from research.official_injury_ingestion import (
    extract_pdf, ingest, parse_cells, report_time, roster_identity,
    schedule_index, schedule_join, stamp,
)

URL = "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-12-10_05_00PM.pdf"
HEADER = "Injury Report: 12/10/26 05:00 PM"
NOW = stamp("2026-12-10T22:00:00Z")
FIRST = ["12/10/2026", "07:00 (ET)", "CHI@ORL", "Chicago Bulls",
         "Example Jr., Alex", "Questionable", "Example reason"]
SECOND = ["", "", "", "", "Example, Sam", "Available", "-"]
MARKER = ["", "", "", "Orlando Magic", "", "", "NOT YET SUBMITTED"]
SCHEDULE = [{"game_date": "2026-12-10", "matchup": "CHI@ORL", "tip_utc": "2026-12-11T00:00:00Z"}]


class IngestionTests(unittest.TestCase):
    def test_report_header_filename_and_timezone(self):
        self.assertEqual(report_time(HEADER, URL), NOW)
        with self.assertRaises(ValueError):
            report_time(HEADER.replace("05:00", "04:00"), URL)
        with self.assertRaises(ValueError):
            report_time(HEADER, URL.replace("ak-static.cms.nba.com", "example.com"))

    def test_dst_and_naive_timestamps(self):
        with self.assertRaises(ValueError):
            report_time("Injury Report: 11/01/26 01:30 AM",
                        URL.replace("2026-12-10_05_00PM", "2026-11-01_01_30AM"))
        with self.assertRaises(ValueError):
            stamp("2026-12-10T17:00:00")

    def test_context_carries_across_pages(self):
        people, teams = parse_cells([[FIRST], [SECOND, MARKER]])
        self.assertEqual(len(people), 2)
        self.assertEqual(people[1]["page"], 2)
        self.assertEqual(people[0]["player"], "Alex Example Jr.")
        self.assertEqual(people[1]["team"], "Chicago Bulls")
        self.assertEqual(teams[1]["submission"], "NOT_YET_SUBMITTED")

    def test_new_date_and_matchup_reset_context(self):
        tomorrow = ["12/11/2026", "08:00 (ET)", "SAS@BOS", "San Antonio Spurs",
                    "Example, Taylor", "Out", "Rest"]
        people, _ = parse_cells([[FIRST, tomorrow]])
        self.assertEqual(people[1]["game_date"], "2026-12-11")
        self.assertEqual(people[1]["matchup"], "SAS@BOS")
        with self.assertRaises(ValueError):
            parse_cells([[FIRST, ["12/11/2026", "", "", "", "", "", ""]]])

    def test_conflicts_and_unknown_layout_rejected(self):
        for bad in (["", "", "", "Boston Celtics", "Example, Pat", "Out", "Rest"],
                    ["", "", "", "", "Example, Pat", "Unknown", "Rest"],
                    FIRST, ["", "", "", "", "", "", "NOT YET SUBMITTED"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_cells([[FIRST, bad]])
        with self.assertRaises(ValueError):
            parse_cells([[SECOND]])

    def test_explicit_no_listed_players_not_active_roster(self):
        _, groups = parse_cells([[FIRST, ["", "", "", "Orlando Magic", "", "", "NONE"]]])
        self.assertEqual(groups[1]["submission"], "NO_LISTED_PLAYERS")
        self.assertNotIn("active", groups[1])

    def test_schedule_uses_utc_not_guessed_am_pm(self):
        record = parse_cells([[FIRST]])[0][0]
        joined = schedule_join(record, schedule_index(SCHEDULE), NOW)
        self.assertEqual(joined["minutes_to_tip"], 120)
        self.assertTrue(joined["pregame"])
        self.assertFalse(schedule_join(record, schedule_index(SCHEDULE),
                                       stamp("2026-12-11T00:00:00Z"))["pregame"])
        self.assertEqual(schedule_join(record, {}, NOW)["schedule_state"], "MISSING_OR_AMBIGUOUS")
        wrong = [dict(SCHEDULE[0], tip_utc="2026-12-10T23:30:00Z")]
        self.assertEqual(schedule_join(record, schedule_index(wrong), NOW)["schedule_state"],
                         "CLOCK_CONFLICT")
        with self.assertRaises(ValueError):
            schedule_index([dict(SCHEDULE[0], tip_utc="2026-12-12T00:00:00Z")])

    def test_roster_identity_only_prior_latest_team_snapshot(self):
        record = parse_cells([[FIRST]])[0][0]
        row = {"team": "Chicago Bulls", "player": "Alex Example Jr.",
               "player_id": "101", "observed_at_utc": "2026-12-10T20:00:00Z"}
        future = dict(row, player_id="999", observed_at_utc="2026-12-10T23:00:00Z")
        self.assertEqual(roster_identity(record, [row, future], NOW)["player_id"], "101")
        self.assertIsNone(roster_identity(record, [future], NOW)["player_id"])
        self.assertIsNone(roster_identity(record, [row, dict(row, player_id="102")], NOW)["player_id"])
        self.assertIsNone(roster_identity(record, [dict(row, team="Boston Celtics")], NOW)["player_id"])

    def test_ingestion_metadata_and_retrieval_provenance(self):
        with patch("research.official_injury_ingestion.extract_pdf", return_value=(HEADER, [[FIRST, MARKER]])):
            result = ingest(b"fixture", URL, SCHEDULE)
            self.assertEqual(result["report_utc"], NOW.isoformat())
            self.assertIsNone(result["retrieved_at_utc"])
            self.assertEqual(len(result["sha256"]), 64)
            self.assertEqual(result["listed_players"][0]["identity_state"], "NO_TIMELY_ROSTER")
            with self.assertRaises(ValueError):
                ingest(b"fixture", URL, SCHEDULE, retrieved_at="2026-12-10T21:00:00Z")


def fake_page(n, total, include_header, content):
    """Synthetic geometry, not a copied NBA report. Horizontal rules delimit records."""
    words, edges = [], []
    anchors = [20, 100, 190, 250, 400, 550, 630]
    def add(text, x, y):
        for token in text.split():
            words.append({"text": token, "x0": x, "top": y, "bottom": y+8})
            x += len(token)*4+3
    add(HEADER, 250, 25)
    if include_header:
        for x, h in zip(anchors, ("Game Date", "Game Time", "Matchup", "Team",
                                 "Player Name", "Current Status", "Reason")):
            add(h, x, 60)
    y = 80 if include_header else 45
    for row in content:
        for x, cell in zip(anchors, row):
            for j, line in enumerate(cell.split("\n")):
                add(line, x, y+j*10)
        y += 30
        edges.append({"orientation": "h", "top": y-4, "x0": 400, "x1": 790})
    add(f"Page {n} of {total}", 380, 460)
    return SimpleNamespace(width=800, edges=edges, extract_words=lambda: words,
                           extract_text=lambda: HEADER + f"\nPage {n} of {total}")


class GeometryTests(unittest.TestCase):
    def test_multipage_layout_and_wrapped_reason(self):
        first = FIRST.copy()
        first[-1] = "Synthetic reason\nsecond line"
        pages = [fake_page(1, 2, True, [first]), fake_page(2, 2, False, [SECOND, MARKER])]
        class PDF:
            def __enter__(self): return SimpleNamespace(pages=pages)
            def __exit__(self, *args): pass
        with patch.dict(sys.modules, {"pdfplumber": SimpleNamespace(open=lambda _: PDF())}):
            header, cell_pages = extract_pdf(b"fixture")
        self.assertEqual(header, HEADER)
        records, groups = parse_cells(cell_pages)
        self.assertEqual(records[0]["reason_raw"], "Synthetic reason second line")
        self.assertEqual(records[1]["page"], 2)
        self.assertEqual(groups[1]["submission"], "NOT_YET_SUBMITTED")


if __name__ == "__main__":
    unittest.main()
