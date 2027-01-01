import unittest
from copy import deepcopy

from research.official_injury_identity_shadow import IdentityError
from research.official_injury_participation_shadow import audit, feed_quality, participation

DAY = "2026-12-31"
A, H = "San Antonio Spurs", "Charlotte Hornets"
REPORT = {"published_at_et": "2026-12-31T19:30:00-05:00", "sections": [
    {"game_date": DAY, "matchup": "SAS@CHA", "team": A, "submission": "LISTED",
     "players": [{"name": "Alex Example", "status": "OUT"},
                 {"name": "Blair Example Jr.", "status": "QUESTIONABLE"},
                 {"name": "Casey Example", "status": "OUT"}]},
    {"game_date": DAY, "matchup": "SAS@CHA", "team": H, "submission": "NOT_YET_SUBMITTED",
     "players": []},
]}
SCORES = [{"game_date": DAY, "game_id": "900", "home_team": H, "away_team": A,
           "status": "STATUS_FINAL", "is_final": "True"}]
LEDGER = [{"date": DAY, "home": H, "away": A, "tip": "2027-01-01T01:00Z",
           "prediction_generated_at": "2026-12-31T15:00Z",
           "recorded_at_utc": "2026-12-31T15:01Z"}]


def box(name="Alex Example", pid="100", home=False, **kwargs):
    return {"game_date": DAY, "game_id": "900", "player_id": pid, "player_name": name,
            "team_location": "Charlotte" if home else "San Antonio",
            "team_name": "Hornets" if home else "Spurs", "team_abbr": "CHA" if home else "SA",
            "home_away": "home" if home else "away", "did_not_play": "False",
            "minutes": "12", "source": "espn_api", **kwargs}


# Python dict merge permits field overrides in fixtures.
def changed(row, **kwargs):
    return row | kwargs


def prior(name="Alex Example", pid="100", **kwargs):
    return changed(box(name, pid), game_date="2026-12-30", **kwargs)


BOX = [box(), changed(box("Blair Example Jr", "101"), did_not_play="True", minutes="0"),
       box("Other Example", "102", home=True)]
HISTORY = [prior()]


def run(report=REPORT, history=HISTORY, scores=SCORES, boxes=BOX, ledger=LEDGER, feed=None):
    return audit(report, DAY, history, scores, boxes, ledger, feed)


class ParticipationShadowTests(unittest.TestCase):
    def test_pre_tip_prior_id_and_explicit_dnp_only(self):
        r = run()
        self.assertEqual(r["publication_timing_counts"], {"BEFORE_SCHEDULED_TIP": 1})
        self.assertEqual(r["participation_counts"], {"PLAYED": 1, "DNP_EXPLICIT": 1, "UNKNOWN": 1})
        self.assertEqual(r["identity_evidence_counts"], {"PRIOR_ID_CORROBORATED_IN_BOX": 1,
                         "POSTGAME_NAME_TEAM_CANDIDATE": 1, "NOT_LISTED_IN_BOX": 1})
        self.assertEqual(r["out_played_review_count"], 1)
        self.assertEqual(r["verified_pretip_roster_memberships"], 0)
        self.assertEqual(r["team_submission_counts"], {"LISTED": 1, "NOT_YET_SUBMITTED": 1})
        self.assertFalse(r["model_override"])
        self.assertTrue(all(not x["pre_tip_roster_verified"] and not x["model_override"] for x in r["rows"]))

    def test_post_tip_report_excluded_from_review(self):
        report = deepcopy(REPORT)
        report["published_at_et"] = "2026-12-31T20:00:00-05:00"
        out = run(report=report)
        self.assertEqual(out["before_scheduled_tip_rows"], 0)
        self.assertEqual(out["out_played_review_count"], 0)
        self.assertEqual(out["participation_counts"]["PLAYED"], 1)

    def test_late_ledger_and_future_prediction_not_used(self):
        for row in (changed(LEDGER[0], recorded_at_utc="2027-01-01T00:31Z"),
                    changed(LEDGER[0], prediction_generated_at="2027-01-01T00:00Z"),
                    changed(LEDGER[0], tip="2027-01-02T01:00Z")):
            self.assertEqual(run(ledger=[row])["publication_timing_counts"],
                             {"NO_PRIOR_ARCHIVED_TIP": 1})

    def test_conflicting_tips_fail_closed(self):
        out = run(ledger=LEDGER + [changed(LEDGER[0], tip="2027-01-01T01:10Z")])
        self.assertEqual(out["publication_timing_counts"], {"CONFLICTING_ARCHIVED_TIPS": 1})
        self.assertEqual(out["out_played_review_count"], 0)

    def test_same_day_history_not_promoted(self):
        out = run(history=[box()])
        row = out["rows"][0]
        self.assertIsNone(row["prior_espn_id_candidate"])
        self.assertEqual(row["postgame_identity_evidence"], "POSTGAME_NAME_TEAM_CANDIDATE")

    def test_conflicting_historical_id_rejected(self):
        row = run(history=[prior(pid="999")])["rows"][0]
        self.assertEqual(row["postgame_identity_evidence"], "BOX_IDENTITY_CONFLICT")
        self.assertEqual(row["actual_participation"], "UNKNOWN")

    def test_ambiguous_history_and_cross_team_name_rejected(self):
        row = run(history=[prior(), prior(pid="999")])["rows"][0]
        self.assertEqual(row["postgame_identity_evidence"], "HISTORY_AMBIGUOUS")
        row = run(boxes=BOX+[box("Alex Example", "103", home=True)])["rows"][0]
        self.assertEqual(row["postgame_identity_evidence"], "BOX_IDENTITY_CONFLICT")

    def test_wrong_team_or_id_duplicate_or_non_espn_invalidates_game(self):
        for rows in (BOX+[box("Fourth Example", "100", home=True)],
                     [changed(BOX[0], team_abbr="CHA")]+BOX[1:],
                     [changed(BOX[0], source="unknown")]+BOX[1:],
                     BOX[:2]):
            with self.subTest(rows=rows):
                out = run(boxes=rows)
                self.assertEqual(out["invalid_box_games"], 1)
                self.assertEqual(out["participation_counts"], {"UNKNOWN": 3})

    def test_unlisted_is_not_dnp(self):
        row = run()["rows"][2]
        self.assertEqual(row["postgame_identity_evidence"], "NOT_LISTED_IN_BOX")
        self.assertEqual(row["actual_participation"], "UNKNOWN")
        self.assertIsNone(row["actual_minutes"])

    def test_uncertain_playing_flags_and_invalid_minutes(self):
        for kwargs in ({"minutes": "0"}, {"minutes": "nan"}, {"minutes": "-1"},
                       {"did_not_play": "True", "minutes": "12"}, {"did_not_play": ""}):
            self.assertEqual(participation(changed(box(), **kwargs)), ("UNKNOWN", None))
        self.assertEqual(participation(changed(box(), did_not_play="True", minutes="")),
                         ("DNP_EXPLICIT", None))

    def test_score_missing_or_nonfinal_never_grade(self):
        for scores in ([], [changed(SCORES[0], status="STATUS_SCHEDULED", is_final="False")]):
            out = run(scores=scores, boxes=[])
            self.assertEqual(out["participation_counts"], {"UNKNOWN": 3})
        self.assertEqual(run(scores=[], boxes=[])["report_games_missing_scores"], ["SAS@CHA"])
        with self.assertRaises(IdentityError):
            run(scores=[], boxes=BOX)

    def test_score_game_missing_report_and_duplicate_scores(self):
        extra = changed(SCORES[0], game_id="901", away_team="Boston Celtics", home_team="Utah Jazz")
        out = run(scores=SCORES+[extra])
        self.assertEqual(out["score_games_missing_report"], ["BOS@UTA"])
        with self.assertRaises(IdentityError):
            run(scores=SCORES+SCORES)

    def test_wrong_date_score_box_feed_fail_closed(self):
        with self.assertRaises(IdentityError):
            run(scores=[changed(SCORES[0], game_date="2027-01-01")])
        with self.assertRaises(IdentityError):
            run(boxes=[changed(BOX[0], game_date="2027-01-01")])
        with self.assertRaises(IdentityError):
            run(feed=[{"game_date": "2027-01-01"}])

    def test_feed_counts_do_not_imply_coverage(self):
        feed = [{"game_date": DAY, "team": "", "player": "Alex Example", "player_id": ""},
                {"game_date": DAY, "team": H, "player": "Blair Example", "player_id": "100"}]
        quality = run(feed=feed)["feed_identity_quality"]
        self.assertEqual(quality["identity_field_status"], "INCOMPLETE")
        self.assertEqual(quality["missing_or_unknown_team"], 1)
        self.assertEqual(quality["missing_or_invalid_id"], 1)
        self.assertEqual(quality["team_id_name_present"], 1)
        self.assertEqual(quality["scheduled_teams_with_any_team_scoped_rows"], 1)
        self.assertFalse(quality["submission_coverage_verified"])
        self.assertEqual(feed_quality(feed[1:], DAY, {H})["identity_field_status"], "PRESENT_NOT_VERIFIED")
        self.assertEqual(feed_quality([], DAY, {H})["identity_field_status"], "EMPTY_UNKNOWN")

    def test_inputs_unchanged(self):
        report, history, scores, boxes, ledger = deepcopy((REPORT,HISTORY,SCORES,BOX,LEDGER))
        run(report, history, scores, boxes, ledger)
        self.assertEqual((report, history, scores, boxes, ledger), (REPORT,HISTORY,SCORES,BOX,LEDGER))


if __name__ == "__main__":
    unittest.main()
