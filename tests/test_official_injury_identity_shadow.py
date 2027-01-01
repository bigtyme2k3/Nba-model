import unittest
from copy import deepcopy

from research.official_injury_identity_shadow import IdentityError, audit_identity

REPORT = {
    "published_at_et": "2026-12-31T19:30:00-05:00",
    "input_sha256": "fixture",
    "sections": [
        {"game_date": "2026-12-31", "matchup": "SAS@CHA", "team": "San Antonio Spurs",
         "submission": "LISTED", "players": [{"name": "Avery Example", "status": "OUT"},
                                               {"name": "Blaír Example Jr.", "status": "QUESTIONABLE"}]},
        {"game_date": "2026-12-31", "matchup": "SAS@CHA", "team": "Charlotte Hornets",
         "submission": "LISTED", "players": [{"name": "Casey Example", "status": "AVAILABLE"}]},
        {"game_date": "2027-01-01", "matchup": "SAS@WAS", "team": "San Antonio Spurs",
         "submission": "NOT_YET_SUBMITTED", "players": []},
        {"game_date": "2027-01-01", "matchup": "SAS@WAS", "team": "Washington Wizards",
         "submission": "LISTED", "players": [{"name": "Drew Example", "status": "OUT"}]},
    ],
}


def historical(name="Avery Example", player_id="100", team="San Antonio Spurs",
               day="2026-12-29", source="espn_api", **extra):
    return {"game_date": day, "team": team, "player": name, "player_id": player_id,
            "source": source, **extra}


def roster(name="Avery Example", player_id="100", team="San Antonio Spurs",
           captured="2026-12-31T18:00:00-05:00", source="fixture_roster", namespace="ESPN_ATHLETE"):
    return {"snapshot_at": captured, "team": team, "player": name, "player_id": player_id,
            "id_namespace": namespace, "source": source}


def raw_box(**extra):
    return {"game_date": "2026-12-30", "player_name": "Avery Example", "player_id": "100",
            "team_name": "Spurs", "team_location": "San Antonio", "team_abbr": "SA",
            "source": "espn_api", "did_not_play": "True", **extra}


def row(audit, name="Avery Example"):
    return next(r for r in audit["rows"] if r["name"] == name)


class IdentityShadowTests(unittest.TestCase):
    def test_prior_box_is_candidate_not_membership_confirmation(self):
        original = deepcopy(REPORT)
        audit = audit_identity(REPORT, [historical()])
        r = row(audit)
        self.assertEqual(r["history_status"], "RECENT_PRIOR_BOX_CANDIDATE")
        self.assertEqual(r["candidate_espn_id"], "100")
        self.assertEqual(r["id_namespace"], "ESPN_ATHLETE")
        self.assertEqual(r["roster_status"], "NO_ROSTER_SNAPSHOT")
        self.assertIsNone(r["roster_espn_id"])
        self.assertFalse(r["current_membership_verified"])
        self.assertFalse(r["model_override"])
        self.assertEqual(REPORT, original)

    def test_stale_box_is_explicit_candidate(self):
        r = row(audit_identity(REPORT, [historical(day="2026-10-21")]))
        self.assertEqual(r["history_status"], "STALE_PRIOR_BOX_CANDIDATE")
        self.assertEqual(r["days_since_box"], 71)

    def test_current_and_next_day_exclude_same_day_and_future(self):
        r = audit_identity(REPORT, [
            historical(day="2026-12-31"),
            historical("Drew Example", "101", "Washington Wizards", day="2026-12-31"),
            historical("Drew Example", "102", "Washington Wizards", day="2027-01-01"),
        ])
        self.assertEqual(row(r)["history_status"], "NO_PRIOR_NAME")
        self.assertEqual(row(r, "Drew Example")["history_status"], "NO_PRIOR_NAME")
        self.assertEqual(row(r, "Drew Example")["prior_box_date_cutoff_exclusive"], "2026-12-31")

    def test_ignore_unattributed_non_espn_and_old_season(self):
        audit = audit_identity(REPORT, [
            historical(source=""), historical(source="nba_api"), historical(day="2026-06-30"),
        ])
        self.assertEqual(row(audit)["history_status"], "NO_PRIOR_NAME")
        self.assertEqual(audit["history_rows_in_prior_window"], 0)

    def test_trade_latest_team_not_old_team(self):
        audit = audit_identity(REPORT, [historical(day="2026-12-10"),
                                        historical(team="Charlotte Hornets", day="2026-12-30")])
        r = row(audit)
        self.assertEqual(r["history_status"], "LATEST_BOX_OTHER_TEAM")
        self.assertIsNone(r["candidate_espn_id"])
        self.assertEqual(r["latest_box_team"], "Charlotte Hornets")

    def test_same_date_multiple_teams_rejected(self):
        r = row(audit_identity(REPORT, [historical(), historical(team="Charlotte Hornets")]))
        self.assertEqual(r["history_status"], "AMBIGUOUS_LATEST_BOX_IDENTITY")
        self.assertIsNone(r["candidate_espn_id"])

    def test_equal_name_multiple_ids_rejected(self):
        r = row(audit_identity(REPORT, [historical(), historical(player_id="101")]))
        self.assertEqual(r["history_status"], "AMBIGUOUS_NAME_IDS")
        self.assertIsNone(r["candidate_espn_id"])

    def test_same_id_multiple_names_latest_rejected(self):
        r = row(audit_identity(REPORT, [historical(), historical(name="Different Example")]))
        self.assertEqual(r["history_status"], "AMBIGUOUS_LATEST_BOX_IDENTITY")
        self.assertIsNone(r["candidate_espn_id"])

    def test_name_punctuation_and_diacritics_not_suffix_stripping(self):
        audit = audit_identity(REPORT, [
            historical(name="Blair Example Jr", player_id="101"),
            historical(name="Blair Example", player_id="102"),
        ])
        self.assertEqual(row(audit, "Blaír Example Jr.")["candidate_espn_id"], "101")

    def test_raw_dnp_rows_preserve_listing_not_availability(self):
        r = row(audit_identity(REPORT, [raw_box()]))
        self.assertEqual(r["candidate_espn_id"], "100")
        self.assertEqual(r["latest_box_listing"], "DNP_LISTED")
        self.assertEqual(r["report_status"], "OUT")
        self.assertFalse(r["current_membership_verified"])

    def test_team_abbr_conflict_fails(self):
        invalid = raw_box()
        invalid["team_abbr"] = "CHA"
        with self.assertRaisesRegex(IdentityError, "abbreviation"):
            audit_identity(REPORT, [invalid])

    def test_reject_missing_invalid_id(self):
        for value in ("", "100.0", "NBA-100"):
            with self.subTest(value=value), self.assertRaisesRegex(IdentityError, "athlete ID"):
                audit_identity(REPORT, [historical(player_id=value)])

    def test_exact_dated_roster_match_not_authenticated(self):
        audit = audit_identity(REPORT, [historical()], [roster()])
        r = row(audit)
        self.assertEqual(r["roster_status"], "EXACT_DATED_ROSTER_MATCH")
        self.assertEqual(r["roster_espn_id"], "100")
        self.assertFalse(r["current_membership_verified"])
        self.assertEqual(audit["roster_snapshot"]["source_authentication"], "NOT_PERFORMED")
        self.assertEqual(row(audit, "Casey Example")["roster_status"], "NOT_LISTED_IN_ROSTER")
        self.assertFalse(audit["roster_snapshot"]["coverage_verified"])

    def test_roster_can_id_player_without_prior_box(self):
        r = row(audit_identity(REPORT, [], [roster()]))
        self.assertEqual(r["history_status"], "NO_PRIOR_NAME")
        self.assertEqual(r["roster_espn_id"], "100")

    def test_roster_other_team_no_auto_join(self):
        r = row(audit_identity(REPORT, [], [roster(team="Charlotte Hornets")]))
        self.assertEqual(r["roster_status"], "ROSTER_OTHER_TEAM")
        self.assertIsNone(r["roster_espn_id"])

    def test_conflicting_roster_id_and_history_rejected_even_after_trade(self):
        audit = audit_identity(REPORT, [historical(team="Charlotte Hornets")], [roster(player_id="101")])
        r = row(audit)
        self.assertEqual(r["roster_status"], "ROSTER_HISTORY_ID_CONFLICT")
        self.assertIsNone(r["roster_espn_id"])

    def test_new_roster_same_id_can_document_trade_without_rewriting_history(self):
        r = row(audit_identity(REPORT, [historical(team="Charlotte Hornets")], [roster()]))
        self.assertEqual(r["history_status"], "LATEST_BOX_OTHER_TEAM")
        self.assertEqual(r["roster_status"], "EXACT_DATED_ROSTER_MATCH")
        self.assertEqual(r["roster_espn_id"], "100")

    def test_duplicate_roster_name_on_team_or_id_across_teams_rejected(self):
        for ambiguous in [roster(player_id="101"), roster(team="Charlotte Hornets")]:
            with self.subTest(row=ambiguous):
                r = row(audit_identity(REPORT, [], [roster(), ambiguous]))
                self.assertEqual(r["roster_status"], "AMBIGUOUS_ROSTER_IDENTITY")
                self.assertIsNone(r["roster_espn_id"])

    def test_same_name_distinct_team_explicit_roster_can_disambiguate(self):
        r = row(audit_identity(REPORT, [], [roster(), roster(team="Charlotte Hornets", player_id="101")]))
        self.assertEqual(r["roster_espn_id"], "100")

    def test_future_stale_or_offset_free_snapshot_fails_closed(self):
        for stamp in ["2026-12-31T19:31:00-05:00", "2026-12-30T19:29:00-05:00", "2026-12-31T18:00:00"]:
            with self.subTest(stamp=stamp), self.assertRaises(IdentityError):
                audit_identity(REPORT, [], [roster(captured=stamp)])

    def test_mixed_snapshot_time_or_source_rejected(self):
        for other in [roster(name="Casey Example", captured="2026-12-31T17:00:00-05:00"),
                      roster(name="Casey Example", source="different")]:
            with self.subTest(other=other), self.assertRaisesRegex(IdentityError, "one nonempty"):
                audit_identity(REPORT, [], [roster(), other])

    def test_nba_id_namespace_rejected(self):
        with self.assertRaisesRegex(IdentityError, "ESPN_ATHLETE"):
            audit_identity(REPORT, [], [roster(namespace="NBA_PLAYER")])

    def test_empty_roster_rejected_not_silently_treated_complete(self):
        with self.assertRaisesRegex(IdentityError, "nonempty roster"):
            audit_identity(REPORT, [], [])

    def test_past_game_date_never_cleared_by_next_day_snapshot(self):
        report = deepcopy(REPORT)
        report["sections"][0]["game_date"] = "2026-12-30"
        r = row(audit_identity(report, [], [roster()]))
        self.assertEqual(r["roster_status"], "ROSTER_AFTER_GAME_DATE")
        self.assertIsNone(r["roster_espn_id"])

    def test_report_date_counts_and_unsubmitted_teams(self):
        audit = audit_identity(REPORT, [], None)
        self.assertEqual(audit["by_slate"]["2026-12-31"]["player_rows"], 3)
        self.assertEqual(audit["by_slate"]["2027-01-01"]["player_rows"], 1)
        self.assertEqual({r["roster_status"] for r in audit["rows"]}, {"NO_ROSTER_SNAPSHOT"})


if __name__ == "__main__":
    unittest.main()
