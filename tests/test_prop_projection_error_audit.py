import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from research.prop_projection_error_audit import collect, make_observation, paired_ci, summarize
from minutes_calibration import game_key


class PropErrorAuditTests(unittest.TestCase):
    def setUp(self):
        self.row = {"date": "2026-12-14", "market": "PROP", "stat": "PTS",
                    "game": "Toronto Raptors @ Charlotte Hornets", "player": "Example Player",
                    "decision": "PASS", "outcome": "LOSS", "side": "OVER",
                    "sportsbook_key": "fanduel", "odds": -110, "line": 17.5,
                    "projection": 20, "actual": 12, "projected_minutes": 40,
                    "base_projected_minutes": 30, "opportunity_minutes_delta": 10,
                    "prediction_generated_at_utc": "2026-12-14T22:00:00Z",
                    "commence_time": "2026-12-15T00:00:00Z",
                    "graded_at_utc": "2026-12-15T04:00:00Z",
                    "raw_model_probability": .65, "market_probability": .50,
                    "model_probability": .50, "evidence_epoch": "epoch", "model_family_id": "family"}
        self.box = {"game_id": "1", "minutes": "24", "pts": "12", "ast": "3", "home_away": "away",
                    "did_not_play": "False", "position": "G"}
        self.key = game_key(self.row["game"], self.row["player"])
        self.scores = {"1": {"away_team": "Toronto Raptors", "home_team": "Charlotte Hornets",
                             "actual_spread": "21", "home_q1": "30", "home_q2": "30", "home_q3": "30",
                             "away_q1": "20", "away_q2": "25", "away_q3": "25"}}

    def make(self, row=None, box=None, scores=None):
        return make_observation(row if row is not None else self.row,
                                scores if scores is not None else self.scores,
                                {self.key: box if box is not None else self.box})

    def test_exact_decomposition_and_different_benchmarks(self):
        r, reason = self.make()
        self.assertIsNone(reason)
        self.assertEqual(r["at_actual_minutes"], 12)
        self.assertEqual(r["minutes_component"], 8)
        self.assertEqual(r["rate_component"], 0)
        self.assertEqual(r["m2_scaled"], 16.25)
        self.assertEqual(r["q3_margin"], "20_PLUS")
        self.assertEqual(r["opponent"], "Charlotte Hornets")
        result = summarize([r], intervals=True)
        self.assertEqual(result["model"]["mae"], 8)
        self.assertEqual(result["market_line"]["mae"], 5.5)
        self.assertEqual(result["actual_minutes_oracle"]["mae"], 0)
        self.assertIsNone(result["paired_date_bootstrap"]["oracle_minus_model"]["interval_95"])

    def test_assists_and_under_side(self):
        r, reason = self.make({**self.row, "stat": "AST", "side": "UNDER", "outcome": "WIN",
                               "actual": 3, "line": 4.5, "projection": 4.0})
        self.assertIsNone(reason)
        self.assertEqual(r["win"], 1)
        self.assertAlmostEqual(r["minutes_component"] + r["rate_component"], 1)
        self.assertLess(r["rate_component"], 0)

    def test_fails_closed_on_bad_times_box_grade_price_and_final(self):
        for changes, reason in (
            ({"prediction_generated_at_utc": self.row["commence_time"]}, "INVALID_TIMESTAMPS"),
            ({"prediction_generated_at_utc": "2026-12-14T22:00:00"}, "INVALID_TIMESTAMPS"),
            ({"graded_at_utc": "2026-12-14T23:00:00Z"}, "INVALID_TIMESTAMPS"),
            ({"outcome": "PENDING"}, "NOT_BINARY_GRADED"),
            ({"actual": 13}, "STAT_OR_GRADE_MISMATCH"),
            ({"outcome": "WIN"}, "STAT_OR_GRADE_MISMATCH"),
            ({"line": 12}, "STAT_OR_GRADE_MISMATCH"),
            ({"sportsbook_key": "consensus"}, "NOT_PRICED_BET_OR_PASS"),
        ):
            with self.subTest(changes=changes):
                self.assertEqual(self.make({**self.row, **changes}), (None, reason))
        self.assertEqual(self.make(box={**self.box, "did_not_play": "True"})[1], "DNP_OR_INVALID_MINUTES")
        self.assertEqual(self.make(scores={})[1], "MISSING_OR_MISMATCHED_FINAL")
        self.assertEqual(make_observation(self.row, self.scores, {self.key: None})[1], "MISSING_OR_AMBIGUOUS_BOX")

    def test_missing_probability_and_baseline_do_not_drop_projection(self):
        r, reason = self.make({**self.row, "base_projected_minutes": None, "raw_model_probability": None})
        self.assertIsNone(reason)
        result = summarize([r])
        self.assertEqual(result["n"], 1)
        self.assertEqual(result["probability_same_rows"]["n"], 0)
        self.assertIsNone(result["m2_scaling_sensitivity"]["model_same_rows"])

    def test_duplicate_semantic_key_and_family_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hist = root / "data/history"
            hist.mkdir(parents=True)
            path = hist / "nba_forward_predictions.jsonl"
            with path.open("w") as f:
                for row in (self.row, {**self.row, "sportsbook_key": "draftkings"},
                            {**self.row, "model_family_id": "other"}):
                    f.write(json.dumps(row) + "\n")
            with patch("research.prop_projection_error_audit.load_day") as load_day:
                rows, counts = collect(root, "2026-12-14", "2026-12-14", "epoch", "family")
            self.assertEqual(rows, [])
            self.assertEqual(counts, {"candidate_rows": 2, "AMBIGUOUS_FORECAST": 2})
            load_day.assert_not_called()

    def test_date_resampling_keeps_paired_sample(self):
        obs, _ = self.make()
        rows = [obs, {**obs, "date": "2026-12-13"}, {**obs, "m2_scaled": None}]
        result = paired_ci(rows, "m2_scaled", "pred", draws=100)
        self.assertEqual(result["n"], 2)
        self.assertEqual(result["dates"], 2)
        self.assertEqual(result["mae_delta"], -3.75)
        self.assertEqual(result["interval_95"], [-3.75, -3.75])


if __name__ == "__main__":
    unittest.main()
