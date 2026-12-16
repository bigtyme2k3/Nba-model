import os
import re
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from datetime import datetime, timezone
import sys

from research.official_injury_ingestion import (
    STATUSES, WORD_X_TOLERANCE, extract_pdf, ingest, parse_cells, report_time, roster_identity,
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


def fake_page(n, total, include_header, content, calls=None):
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
    calls = [] if calls is None else calls

    def extract_words(**kwargs):
        calls.append(("words", kwargs))
        return words

    def extract_text(**kwargs):
        calls.append(("text", kwargs))
        return HEADER + f"\nPage {n} of {total}"
    return SimpleNamespace(width=800, edges=edges, extract_words=extract_words, extract_text=extract_text)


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

    def test_extraction_uses_tight_word_spacing(self):
        """Official PDFs have no space glyphs; the default tolerance merges words."""
        calls = []
        pages = [fake_page(1, 1, True, [FIRST], calls)]
        class PDF:
            def __enter__(self): return SimpleNamespace(pages=pages)
            def __exit__(self, *args): pass
        with patch.dict(sys.modules, {"pdfplumber": SimpleNamespace(open=lambda _: PDF())}):
            extract_pdf(b"fixture")
        self.assertEqual({kind for kind, _ in calls}, {"words", "text"})
        self.assertTrue(all(kw.get("x_tolerance") == WORD_X_TOLERANCE == 1.5 for _, kw in calls))


# Counts verified by hand against the original pages on Dec 10, 2026:
# (pages, listed players, players by status, team groups by submission state).
KNOWN_REPORTS = {
    "Injury-Report_2026-11-20_08_45AM.pdf": (7, 95, {"OUT": 76, "QUESTIONABLE": 13, "PROBABLE": 4,
                                                     "DOUBTFUL": 1, "AVAILABLE": 1},
                                             {"LISTED_PLAYERS": 18, "NOT_YET_SUBMITTED": 12}),
    "Injury-Report_2026-11-26_12_00PM.pdf": (2, 0, {}, {"NOT_YET_SUBMITTED": 22}),
    "Injury-Report_2026-12-10_05_00PM.pdf": (8, 123, {"OUT": 99, "QUESTIONABLE": 14, "AVAILABLE": 7,
                                                      "PROBABLE": 2, "DOUBTFUL": 1},
                                             {"LISTED_PLAYERS": 26}),
}
PDF_DIR = os.environ.get("NBA_INJURY_PDF_DIR")


@unittest.skipUnless(PDF_DIR, "set NBA_INJURY_PDF_DIR to a local folder of official report PDFs")
class RealPdfTests(unittest.TestCase):
    """Opt-in regression on real official PDFs kept outside the repository.

    Files must keep their official names (Injury-Report_YYYY-MM-DD_HH_MMAM.pdf). Every file is
    parsed and cross-checked against an independent count of status words in the status column;
    the three hand-verified reports must also match their recorded counts exactly.
    """

    @classmethod
    def setUpClass(cls):
        try:
            import pdfplumber
        except ImportError:
            raise unittest.SkipTest("pip install -r research/requirements-official-injury.txt")
        cls.pdfplumber = pdfplumber
        cls.files = sorted(Path(PDF_DIR).glob("Injury-Report_*.pdf"))
        if not cls.files:
            raise unittest.SkipTest(f"no Injury-Report_*.pdf files in {PDF_DIR}")

    def status_words(self, blob):
        """Status tokens between the Current Status and Reason column anchors, per page."""
        import io
        count, anchors = 0, None
        with self.pdfplumber.open(io.BytesIO(blob)) as pdf:
            for page in pdf.pages:
                words = page.extract_words(x_tolerance=WORD_X_TOLERANCE)
                head = {w["text"]: w["x0"] for w in words if w["text"] in ("Current", "Reason")}
                if len(head) == 2:
                    anchors = (head["Current"] - 3, head["Reason"] - 3)
                count += sum(anchors[0] <= w["x0"] < anchors[1] and w["text"].upper() in STATUSES
                             for w in words)
        return count

    def test_every_local_report_parses_completely(self):
        for path in self.files:
            with self.subTest(report=path.name):
                blob = path.read_bytes()
                url = "https://ak-static.cms.nba.com/referee/injury/" + path.name
                header, pages = extract_pdf(blob)
                with self.pdfplumber.open(path) as pdf:
                    self.assertEqual(len(pages), len(pdf.pages))
                when = re.search(r"(\d{4}-\d{2}-\d{2})_(\d{2})_(\d{2})([AP]M)", path.name)
                published = report_time(header, url)        # header must agree with file name
                self.assertEqual(published.tzinfo, timezone.utc)
                records, groups = parse_cells(pages)
                self.assertEqual(len(records), self.status_words(blob))
                self.assertTrue(all(r["reason_raw"] for r in records))
                self.assertTrue(all(g["submission"] for g in groups))
                self.assertTrue(when)

    def test_hand_verified_reports_match_recorded_counts(self):
        known = [p for p in self.files if p.name in KNOWN_REPORTS]
        if not known:
            self.skipTest("none of the hand-verified reports are in NBA_INJURY_PDF_DIR")
        for path in known:
            with self.subTest(report=path.name):
                n_pages, n_players, by_status, by_group = KNOWN_REPORTS[path.name]
                header, pages = extract_pdf(path.read_bytes())
                records, groups = parse_cells(pages)
                self.assertEqual(len(pages), n_pages)
                self.assertEqual(len(records), n_players)
                self.assertEqual(dict(Counter(r["status"] for r in records)), by_status)
                self.assertEqual(dict(Counter(g["submission"] for g in groups)), by_group)


if __name__ == "__main__":
    unittest.main()
