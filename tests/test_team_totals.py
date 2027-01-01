import json
import tempfile
import unittest
from pathlib import Path

from game_predictions_report import phase_records, SEASON_START
from team_totals import (team_score_pair, game_team_totals, derived_totals, pretip,
                         phase_team_totals, defense_ranks, summarize)
from teams import TEAM_NAMES


D = "2026-12-22"
AWAY, HOME = "Detroit Pistons", "Oklahoma City Thunder"
KEY = f"{D}|{AWAY}|{HOME}"
ROW = {"date": D, "game": f"{AWAY} @ {HOME}", "away": AWAY, "home": HOME,
       "phase": "EARLY", "pred_home_margin": 1.6, "pred_total": 222,
       "pred_winner": HOME, "market_home_line": -1.5, "market_total": 218.62,
       "tip": "2026-12-23T01:10Z", "prediction_generated_at": "2026-12-22T15:00:00Z",
       "recorded_at_utc": "2026-12-22T15:01:00Z"}


class TeamTotalsTests(unittest.TestCase):
    def test_model_and_market_signs(self):
        self.assertEqual(team_score_pair(222, 1.6), {"home": 111.8, "away": 110.2})
        self.assertEqual(team_score_pair(220, -6), {"home": 107, "away": 113})
        self.assertEqual(team_score_pair(220, 0), {"home": 110, "away": 110})
        self.assertEqual(derived_totals(222, 1.6, 218.62, -1.5)["market_implied"],
                         {"home": 110.06, "away": 108.56})
        self.assertEqual(derived_totals(220, -6, 220, 4)["market_implied"], {"home": 108, "away": 112})

    def test_missing_inputs_fail_closed_independently(self):
        for total, margin in [(None, 2), (220, None), (0, 0), (220, 221),
                              (float("nan"), 2), (220, float("inf")), (True, 0)]:
            self.assertIsNone(team_score_pair(total, margin))
        self.assertEqual(game_team_totals({"spread": {"pred": 4}, "totals": {"pred": 220}}),
                         {"model": {"home": 112, "away": 108}, "market_implied": None})
        self.assertEqual(game_team_totals({}), {"model": None, "market_implied": None})
        self.assertIsNone(derived_totals(None, 2, 220, -3)["model"])

    def test_pretip_includes_eastern_slate_date_and_ordered_times(self):
        self.assertTrue(pretip(ROW))
        for bad in [{"recorded_at_utc": ROW["tip"]}, {"recorded_at_utc": "2026-12-22T14:59:00Z"},
                    {"prediction_generated_at": None}, {"tip": "2026-12-23T01:10"},
                    {"date": "2026-12-23"}]:
            self.assertFalse(pretip({**ROW, **bad}))

    def test_actuals_and_independent_phase_samples(self):
        rows = [ROW, {**ROW, "phase": "ADJUSTED", "pred_total": 224, "market_total": None},
                {**ROW, "pred_total": 244}]
        report, details = phase_team_totals(rows, {KEY: (117, 127)}, SEASON_START)
        early, adjusted = (report["phases"][phase] for phase in ("EARLY", "ADJUSTED"))
        self.assertEqual(early["team_games"], 2)
        self.assertAlmostEqual(early["model_mae"], 11)
        self.assertAlmostEqual(early["market_implied_mae"], 12.69)
        self.assertEqual(early["directions_correct"], 2)
        self.assertEqual(adjusted["team_games"], 2)
        self.assertEqual(adjusted["matched_team_games"], 0)
        self.assertIsNone(adjusted["matched_model_mae"])
        self.assertIsNone(adjusted["market_implied_mae"])
        self.assertEqual(report["excluded_game_phases"], {"duplicate": 1})
        self.assertEqual(details[0]["away"]["team"], AWAY)
        self.assertEqual(details[0]["away"]["actual"], 127)
        self.assertAlmostEqual(details[0]["away"]["model_error"], 16.8)
        self.assertNotIn(2, details)
        self.assertEqual(early["by_venue"]["away"]["team_games"], 1)
        self.assertEqual(early["by_team"][HOME]["team_games"], 1)
        self.assertEqual(early["by_opponent_defense"]["UNRANKED"]["team_games"], 2)

    def test_unverified_or_pending_first_record_is_not_replaced(self):
        report, details = phase_team_totals([{**ROW, "prediction_generated_at": None}, ROW,
                                             {**ROW, "phase": "ADJUSTED"}], {}, SEASON_START)
        self.assertEqual(details, {})
        self.assertEqual(report["excluded_game_phases"],
                         {"unverified_pretip": 1, "duplicate": 1, "no_valid_final": 1})
        self.assertIsNone(report["phases"]["EARLY"]["model_mae"])

    def test_market_equalities_have_no_directional_grade(self):
        r = {**ROW, "market_total": 222, "market_home_line": -1.6}
        report, details = phase_team_totals([r], {KEY: (117, 127)}, SEASON_START)
        self.assertIsNone(details[0]["home"]["direction_correct"])
        self.assertEqual(report["phases"]["EARLY"]["directions_graded"], 0)
        self.assertIsNone(report["phases"]["EARLY"]["direction_rate"])

    def test_defense_ranks_use_prior_dates_and_complete_league(self):
        scores = {}
        for day in range(1, 6):
            for pair in range(0, 30, 2):
                away, home = TEAM_NAMES[pair:pair+2]
                scores[f"2026-12-0{day}|{away}|{home}"] = (101+pair, 100+pair)
        ranks = defense_ranks(scores, D, SEASON_START)
        self.assertEqual(len(ranks), 30)
        self.assertEqual(ranks[TEAM_NAMES[1]], 1)
        self.assertEqual(ranks[TEAM_NAMES[-2]], 30)
        # A huge same-date score and a future score cannot affect earlier ranks.
        scores[KEY] = (200, 50)
        scores[f"2026-12-23|{HOME}|{AWAY}"] = (50, 200)
        self.assertEqual(defense_ranks(scores, D, SEASON_START), ranks)
        self.assertEqual(defense_ranks(scores, "2026-12-05", SEASON_START), {})
        report, details = phase_team_totals([ROW], scores, SEASON_START)
        self.assertEqual(details[0]["home"]["opponent_defense_rank"], ranks[AWAY])
        self.assertEqual(details[0]["away"]["opponent_defense_rank"], ranks[HOME])
        self.assertEqual(sum(r["team_games"] for r in report["phases"]["EARLY"]["by_opponent_defense"].values()), 2)

    def test_report_integration_preserves_game_grades(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "phases.jsonl"
            path.write_text(json.dumps(ROW) + "\n")
            result = phase_records({KEY: (117, 127)}, path)
        self.assertEqual(result["EARLY"]["games"], 1)
        row = result["history"][0]
        self.assertEqual((row["winner_right"], row["ats_right"], row["ou_right"]), (False, False, True))
        self.assertEqual(row["team_totals"]["away"]["model"], 110.2)
        self.assertEqual(result["team_totals"]["phases"]["EARLY"]["team_games"], 2)


if __name__ == "__main__":
    unittest.main()
