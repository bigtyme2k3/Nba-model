import importlib.util
import tempfile
import unittest
from pathlib import Path

from research.official_injury_report_shadow import (
    LayoutPage, ReportError, compare_espn, parse_layout_pages, parse_pdf,
)

PUBLISHED = "Injury Report: 12/31/26 07:15 PM"


def row(day="", tip="", matchup="", team="", player="", status="", reason=""):
    return (day, tip, matchup, team, player, status, reason)


def pages():
    """Fictional players, screenshot-inspired layout, not historical evidence."""
    return [
        LayoutPage(1, 3, PUBLISHED, [
            ("Game Date", "Game Time", "Matchup", "Team", "Player Name", "Current Status", "Reason"),
            row("12/31/2026", "08:00 (ET)", "MIA@OKC", "Miami Heat", "Example, Avery", "Out", "Injury - wrist"),
            row(team="Oklahoma City Thunder", player="Example, Blake", status="Out", reason="Injury - knee"),
        ]),
        LayoutPage(2, 3, PUBLISHED, [
            row(player="Example, Cameron", status="Out", reason="Injury - shoulder"),
            row(reason="surgery"),
            row(tip="09:00 (ET)", matchup="NYK@PHX", team="New York Knicks", player="Example, Devon", status="Available", reason="Injury - ankle"),
            row(player="Example Jr., Emerson", status="Out", reason="Injury - knee"),
            row(team="Phoenix Suns", player="Example, Finley", status="Questionable", reason="Illness"),
            row("01/01/2027", "05:00 (ET)", "SAS@WAS", "San Antonio Spurs", reason="NOT YET SUBMITTED"),
            row(team="Washington Wizards", player="Example, Gray", status="Out", reason="Injury - foot"),
        ]),
        LayoutPage(3, 3, PUBLISHED, [
            row(player="Example, Harper", status="Questionable", reason="G League - Two-Way"),
            row(tip="07:30 (ET)", matchup="LAC@TOR", team="LA Clippers", reason="NOT YET SUBMITTED"),
            row(team="Toronto Raptors", reason="NONE"),
            row(matchup="ORL@DET", team="Orlando Magic", reason="NOT YET SUBMITTED"),
            row(team="Detroit Pistons", player="Example, Indigo", status="Out", reason="Injury - knee"),
        ]),
    ]


def sections(report):
    return {s["team"]: s for s in report["sections"]}


def espn_row(name, status="Out", team="", player_id="", game_date="2026-12-31"):
    return {"game_date": game_date, "player": name, "status": status,
            "team": team, "player_id": player_id, "scraped_at": "2026-12-31T23:52:31Z"}


class LayoutTests(unittest.TestCase):
    def test_page_break_carries_team_and_wrapped_reason(self):
        report = parse_layout_pages(pages())
        okc = sections(report)["Oklahoma City Thunder"]
        self.assertEqual(okc["players"][1]["name"], "Cameron Example")
        self.assertEqual(okc["players"][1]["page"], 2)
        self.assertEqual(okc["players"][1]["reason"], "Injury - shoulder surgery")
        self.assertEqual(okc["players"][1]["status"], "OUT")
        self.assertIsNone(okc["players"][1]["player_id"])

    def test_available_does_not_become_out(self):
        nyk = sections(parse_layout_pages(pages()))["New York Knicks"]
        self.assertEqual(nyk["players"][0]["status"], "AVAILABLE")
        self.assertEqual(nyk["players"][0]["reason"], "Injury - ankle")
        self.assertEqual(nyk["players"][1]["name"], "Emerson Example Jr.")

    def test_day_rollover_same_tip_and_submissions(self):
        report = parse_layout_pages(pages())
        by_team = sections(report)
        self.assertEqual(by_team["San Antonio Spurs"]["submission"], "NOT_YET_SUBMITTED")
        self.assertFalse(by_team["San Antonio Spurs"]["players"])
        self.assertEqual(by_team["Washington Wizards"]["game_date"], "2027-01-01")
        self.assertEqual(by_team["Washington Wizards"]["players"][1]["reason"], "G League - Two-Way")
        self.assertEqual(by_team["Toronto Raptors"]["submission"], "REPORTED_NONE")
        self.assertEqual(by_team["Detroit Pistons"]["tip_label_et"], "07:30 (ET)")
        self.assertEqual(by_team["Detroit Pistons"]["game_date"], "2027-01-01")
        self.assertFalse(report["model_override"])
        self.assertEqual(report["published_at_et"], "2026-12-31T19:15:00-05:00")

    def test_reject_missing_page(self):
        with self.assertRaisesRegex(ReportError, "Missing report pages"):
            parse_layout_pages(pages()[:-1])

    def test_reject_reordered_page(self):
        p = pages()
        with self.assertRaisesRegex(ReportError, "Inconsistent"):
            parse_layout_pages([p[0], p[2], p[1]])

    def test_reject_different_report_version(self):
        p = pages()
        p[1] = LayoutPage(2, 3, "Injury Report: 12/31/26 07:30 PM", p[1].rows)
        with self.assertRaisesRegex(ReportError, "Inconsistent"):
            parse_layout_pages(p)

    def test_reject_orphan_continuation(self):
        p = pages()
        p[0].rows.insert(0, row(player="Example, Unknown", status="Out", reason="Injury - knee"))
        with self.assertRaisesRegex(ReportError, "no team context"):
            parse_layout_pages(p)

    def test_reject_team_not_in_matchup(self):
        p = pages()
        p[0].rows[2] = row(team="Boston Celtics", player="Example, Blake", status="Out", reason="Injury")
        with self.assertRaisesRegex(ReportError, "not in"):
            parse_layout_pages(p)

    def test_reject_incomplete_game_coverage(self):
        p = pages()
        p[2].rows.pop(2)  # TOR explicit none removed
        with self.assertRaisesRegex(ReportError, "Incomplete team coverage"):
            parse_layout_pages(p)

    def test_reject_missing_or_invalid_player_status(self):
        p = pages()
        p[1].rows[0] = row(player="Example, Cameron", status="INVALID", reason="Injury")
        with self.assertRaisesRegex(ReportError, "invalid player/status"):
            parse_layout_pages(p)

    def test_reject_players_after_not_yet_submitted(self):
        p = pages()
        p[1].rows.insert(6, row(player="Example, Unknown", status="Out", reason="Injury"))
        with self.assertRaisesRegex(ReportError, "invalid player/status"):
            parse_layout_pages(p)

    def test_reject_duplicate_name_in_team(self):
        p = pages()
        p[1].rows.insert(4, p[1].rows[3])
        with self.assertRaisesRegex(ReportError, "Duplicate player"):
            parse_layout_pages(p)

    def test_compare_unscoped_missing_and_scoped(self):
        report = parse_layout_pages(pages())
        comparison = compare_espn(report, [
            espn_row("Devon Example", "Day-To-Day"),
            espn_row("Avery Example", team="MIA", player_id="123"),
        ], "2026-12-31")
        rows = {r["player"]: r for r in comparison["rows"]}
        self.assertEqual(rows["Devon Example"]["match_quality"], "UNSCOPED_NAME_CANDIDATE")
        self.assertEqual(rows["Devon Example"]["comparison"], "STATUS_DIFFERS")
        self.assertEqual(rows["Devon Example"]["nba_publication_minus_espn_scrape_seconds"], 1349)
        self.assertEqual(rows["Avery Example"]["match_quality"], "TEAM_NAME_ONLY")
        self.assertEqual(rows["Avery Example"]["comparison"], "STATUS_AGREES")
        self.assertEqual(rows["Finley Example"]["match_quality"], "NOT_LISTED_IN_ESPN")
        self.assertEqual(rows["Finley Example"]["comparison"], "UNKNOWN")
        self.assertNotIn("Gray Example", rows)
        self.assertEqual(comparison["espn_missing_team"], 1)
        self.assertEqual(comparison["espn_missing_player_id"], 1)
        self.assertTrue(all(not r["model_override"] and not r["identity_verified"] for r in rows.values()))

    def test_duplicate_candidate_and_wrong_team_fail_closed(self):
        report = parse_layout_pages(pages())
        comparison = compare_espn(report, [
            espn_row("Devon Example", team="NYK"), espn_row("Devon Example", team="PHX"),
            espn_row("Finley Example", team="NYK"),
        ], "2026-12-31")
        rows = {r["player"]: r for r in comparison["rows"]}
        for name in ["Devon Example", "Finley Example"]:
            self.assertEqual(rows[name]["match_quality"], "AMBIGUOUS_OR_OTHER_TEAM")
            self.assertEqual(rows[name]["comparison"], "UNKNOWN")

    def test_blank_scope_and_offset_free_timestamp(self):
        row = espn_row("Devon Example", "Day-To-Day")
        row.update(team=None, player_id=None, scraped_at="2026-12-31T23:52:31")
        comparison = compare_espn(parse_layout_pages(pages()), [row], "2026-12-31")
        item = next(r for r in comparison["rows"] if r["player"] == "Devon Example")
        self.assertIsNone(item["nba_publication_minus_espn_scrape_seconds"])
        self.assertEqual(comparison["espn_missing_team"], 1)
        self.assertEqual(comparison["espn_missing_player_id"], 1)

    def test_wrong_slate_rejected(self):
        report = parse_layout_pages(pages())
        with self.assertRaisesRegex(ReportError, "ESPN rows"):
            compare_espn(report, [espn_row("Devon Example", game_date="2027-01-01")], "2026-12-31")
        with self.assertRaisesRegex(ReportError, "Expected ISO slate date"):
            compare_espn(report, [], "12/31/2026")
        with self.assertRaisesRegex(ReportError, "slate absent"):
            compare_espn(report, [], "2027-01-02")


@unittest.skipUnless(importlib.util.find_spec("pdfplumber") and importlib.util.find_spec("reportlab"),
                     "Optional PDF research dependencies not installed")
class PDFIntegrationTests(unittest.TestCase):
    def test_synthetic_multipage_pdf_roundtrip(self):
        from reportlab.pdfgen import canvas
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fictional.pdf"
            c = canvas.Canvas(str(path), pagesize=(792, 612))
            for page in pages():
                c.setFont("Helvetica-Bold", 16)
                c.drawCentredString(396, 576, page.published)
                y = 547
                c.setFont("Helvetica", 8)
                for cells in page.rows:
                    for col, cell in enumerate(cells):
                        if cell:
                            c.drawString([18, 106, 181, 246, 395, 550, 631][col], y, cell)
                    c.line(395, y - 7, 775, y - 7)
                    y -= 25
                c.drawCentredString(396, 26, f"Page {page.number} of {page.total}")
                c.showPage()
            c.save()
            report = parse_pdf(path)
            self.assertEqual(report["sections"], parse_layout_pages(pages())["sections"])
            self.assertEqual(len(report["input_sha256"]), 64)

    def test_wrapped_reason_and_name_share_ruled_row(self):
        from reportlab.pdfgen import canvas
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wrapped.pdf"
            c = canvas.Canvas(str(path), pagesize=(792, 612))
            c.setFont("Helvetica-Bold", 16)
            c.drawCentredString(396, 576, PUBLISHED)
            c.setFont("Helvetica", 8)
            for x, text in zip([18, 106, 181, 246, 395, 550], [
                    "12/31/2026", "08:00 (ET)", "MIA@OKC", "Miami Heat", "Example, Avery", "Available"]):
                c.drawString(x, 520, text)
            c.drawString(631, 526, "Injury - left shoulder")
            c.drawString(631, 514, "recovery")
            c.line(395, 500, 775, 500)
            c.drawString(246, 475, "Oklahoma City Thunder")
            c.drawString(631, 475, "NOT YET SUBMITTED")
            c.line(18, 462, 775, 462)
            c.drawCentredString(396, 26, "Page 1 of 1")
            c.save()
            report = parse_pdf(path)
            player = sections(report)["Miami Heat"]["players"][0]
            self.assertEqual(player["status"], "AVAILABLE")
            self.assertEqual(player["reason"], "Injury - left shoulder recovery")
            self.assertEqual(sections(report)["Oklahoma City Thunder"]["submission"], "NOT_YET_SUBMITTED")

    def test_segmented_rules_tight_geometric_spaces_and_page_split(self):
        """Fictional regression for the original PDF engine's geometry."""
        from reportlab.pdfgen import canvas
        from reportlab.pdfbase.pdfmetrics import stringWidth

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "segmented.pdf"
            c = canvas.Canvas(str(path), pagesize=(842, 595))
            positions = [24, 120, 200, 265, 426, 587, 667]

            def tight_text(x, y, text, size=8):
                # The exporter emits separately positioned words, no space glyph.
                # The original 3pt tolerance joined these into a single token.
                c.setFont("Helvetica", size)
                for word in text.split():
                    c.drawString(x, y, word)
                    x += stringWidth(word, "Helvetica", size) + 1.8

            def ruled_row(y, cells):
                for x, cell in zip(positions, cells):
                    tight_text(x, y, cell)
                # Each cell owns only its own rule rather than spanning the row.
                for left, right in [(421, 582), (582, 662), (662, 823)]:
                    c.line(left, y - 7, right, y - 7)

            def heading_and_footer(number):
                tight_text(289, 540, PUBLISHED, 13)
                tight_text(397, 38, f"Page {number} of 2")

            heading_and_footer(1)
            ruled_row(480, ("Game Date", "Game Time", "Matchup", "Team",
                            "Player Name", "Current Status", "Reason"))
            ruled_row(450, row("12/31/2026", "08:00 (ET)", "MIA@OKC", "Miami Heat",
                               "Example, Avery", "Out", "Injury - wrist"))
            ruled_row(410, row(team="Oklahoma City Thunder", player="Example, Blake",
                               status="Available", reason="Injury - left shoulder"))
            c.showPage()
            heading_and_footer(2)
            ruled_row(505, row(reason="soreness"))
            ruled_row(475, row(player="Example, Cameron", status="Questionable",
                               reason="Injury - ankle"))
            ruled_row(445, row("01/01/2027", "05:00 (ET)", "SAS@WAS", "San Antonio Spurs",
                               reason="NOT YET SUBMITTED"))
            ruled_row(415, row(team="Washington Wizards", reason="NONE"))
            c.save()

            report = parse_pdf(path)
            by_team = sections(report)
            self.assertEqual(report["pages"], 2)
            self.assertEqual(by_team["Miami Heat"]["players"][0]["name"], "Avery Example")
            self.assertEqual(by_team["Oklahoma City Thunder"]["players"][0]["reason"],
                             "Injury - left shoulder soreness")
            self.assertEqual(by_team["Oklahoma City Thunder"]["players"][0]["status"], "AVAILABLE")
            self.assertEqual(by_team["Oklahoma City Thunder"]["players"][1]["page"], 2)
            self.assertEqual(by_team["San Antonio Spurs"]["submission"], "NOT_YET_SUBMITTED")
            self.assertEqual(by_team["Washington Wizards"]["game_date"], "2027-01-01")

    def test_unrecognized_pdf_fails_closed(self):
        from reportlab.pdfgen import canvas
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wrong.pdf"
            c = canvas.Canvas(str(path))
            c.drawString(30, 600, "Not a report")
            c.save()
            with self.assertRaisesRegex(ReportError, "missing unique heading/footer"):
                parse_pdf(path)


if __name__ == "__main__":
    unittest.main()
