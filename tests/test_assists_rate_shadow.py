import math
import tempfile
import json
import unittest
from pathlib import Path

from research.assists_rate_shadow import (
    PriorHistory, audit, collect, grade, poisson_side, projection_row, summarize,
)
from minutes_calibration import game_key


class AssistsRateShadowTest(unittest.TestCase):
    def setUp(self):
        self.forecast = {
            "date": "2026-12-14", "game": "Toronto Raptors @ Charlotte Hornets",
            "player": "Test Player", "market": "PROP", "stat": "AST",
            "decision": "PASS", "side": "OVER", "outcome": "WIN",
            "actual": 6, "line": 4.5, "odds": -110, "sportsbook_key": "fanduel",
            "projection": 4.8, "v2_projection": 4.9, "projected_minutes": 36,
            "base_projected_minutes": 28, "projected_role": "STARTER",
            "vacancy_sources": "Test Donor", "raw_model_probability": .6,
            "market_probability": .5, "model_probability": .5,
            "prediction_generated_at_utc": "2026-12-14T15:00:00Z",
            "commence_time": "2026-12-15T00:00:00Z",
            "graded_at_utc": "2026-12-15T08:00:00Z",
            "evidence_epoch": "epoch", "model_family_id": "family",
        }
        self.history = []
        for i in range(1, 7):
            self.history.append(self.box("Test Player", "P", i, 3 if i <= 3 else 6))
            donor = self.box("Test Donor", "D", i, 2)
            if i > 3:
                donor.update(did_not_play="True", minutes="", ast="")
            self.history.append(donor)

    def box(self, name, pid, day, ast, **extra):
        return {"player_name": name, "player_id": pid, "game_id": str(day), "game_date": "2026-12-%02d" % day,
                "team_location": "Toronto", "team_name": "Raptors", "home_away": "away",
                "minutes": "30", "ast": str(ast), "did_not_play": "False",
                "starter": "True", **extra}

    def test_future_and_recent_day_do_not_change_features(self):
        a, why = PriorHistory(self.history).features(self.forecast)
        self.assertIsNone(why)
        extra = [self.box("Test Player", "P", i, 99) for i in (13, 14, 15)]
        b, _ = PriorHistory(self.history + extra).features(self.forecast)
        self.assertEqual(a, b)
        self.assertAlmostEqual(a["rate"], .15)
        self.assertAlmostEqual(a["role_rate"], .15)
        self.assertEqual(a["donors_supported"], 1)
        self.assertAlmostEqual(a["vacancy_rate"], .18)  # capped at 20% of role rate

    def test_early_forecast_uses_its_own_time_cutoff(self):
        early = {**self.forecast, "prediction_generated_at_utc": "2026-12-05T02:00:00Z"}
        f, reason = PriorHistory(self.history).features(early)
        self.assertIsNone(f)
        self.assertEqual(reason, "INSUFFICIENT_PRIOR_MINUTES")

    def test_missing_donor_is_not_absence(self):
        rows = [r for r in self.history if not (r["player_id"] == "D" and r["did_not_play"] == "True")]
        f, _ = PriorHistory(rows).features(self.forecast)
        self.assertEqual(f["donors_recorded"], 1)
        self.assertEqual(f["donors_supported"], 0)
        self.assertEqual(f["vacancy_rate"], f["role_rate"])

    def test_projected_role_shrinks_to_overall(self):
        rows = [dict(r) for r in self.history]
        for r in rows:
            if r["player_id"] == "P" and int(r["game_id"]) <= 3:
                r["starter"] = "False"
        f, _ = PriorHistory(rows).features(self.forecast)
        self.assertAlmostEqual(f["role_rate"], (18 + 120*.15)/(90+120))
        self.assertEqual(f["role_minutes"], 90)

    def test_identity_and_team_fail_closed(self):
        dup = self.box("Test Player", "OTHER", 7, 3)
        self.assertEqual(PriorHistory(self.history + [dup]).features(self.forecast)[1], "UNKNOWN_OR_AMBIGUOUS_PRIOR_PLAYER")
        self.assertEqual(PriorHistory(self.history).features({**self.forecast, "game": "A @ B"})[1], "PRIOR_TEAM_NOT_IN_MATCHUP")
        self.assertEqual(PriorHistory(self.history[:4]).features(self.forecast)[1], "INSUFFICIENT_PRIOR_MINUTES")

    def test_rate_minutes_and_grading(self):
        row, reason = projection_row(self.forecast, PriorHistory(self.history))
        self.assertIsNone(reason)
        self.assertAlmostEqual(row["predictions"]["rate_v1_minutes"], .15*36)
        self.assertAlmostEqual(row["predictions"]["rate_m2"], .15*30)
        self.assertAlmostEqual(row["predictions"]["vacancy_m2"], .18*30)
        key = game_key(self.forecast["game"], self.forecast["player"])
        target = self.box("Test Player", "P", 14, 6)
        graded, reason = grade(self.forecast, row, {key: target}, {"14": {}})
        self.assertIsNone(reason)
        self.assertEqual(graded["win"], 1)
        self.assertEqual(grade(self.forecast, row, {key: {**target, "player_id": "OTHER"}}, {"14": {}})[1], "IDENTITY_OR_TEAM_MISMATCH")
        self.assertEqual(grade(self.forecast, row, {key: {**target, "ast": "2"}}, {"14": {}})[1], "STAT_OR_GRADE_MISMATCH")
        self.assertEqual(grade(self.forecast, row, {key: target}, {})[1], "MISSING_FINAL_BOX_OR_DNP")

    def test_late_or_unpriced_forecast_rejected(self):
        for changes, expected in [
            ({"prediction_generated_at_utc": self.forecast["commence_time"]}, "INVALID_TIMESTAMPS"),
            ({"prediction_generated_at_utc": "2026-12-14T15:00:00"}, "INVALID_TIMESTAMPS"),
            ({"sportsbook_key": "consensus"}, "UNPRICED"),
            ({"outcome": "PENDING"}, "NOT_BINARY_GRADED"),
            ({"projected_minutes": 0}, "INVALID_PROJECTION")]:
            self.assertEqual(projection_row({**self.forecast, **changes}, PriorHistory(self.history))[1], expected)

    def test_poisson_half_line_and_same_row_benchmark(self):
        over = poisson_side(2, .5, "OVER")
        self.assertAlmostEqual(over, 1-math.exp(-2))
        self.assertAlmostEqual(over + poisson_side(2, .5, "UNDER"), 1)
        self.assertIsNone(poisson_side(2, 1, "OVER"))
        row, _ = projection_row(self.forecast, PriorHistory(self.history))
        row.update(actual=6, win=1)
        missing = {**row, "predictions": {**row["predictions"], "v2": None}}
        s = summarize([row, missing], True)
        self.assertEqual(s["n"], 2)
        self.assertEqual(s["v2_common"]["n"], 1)
        self.assertEqual(s["probability_common"]["n"], 2)
        self.assertIsNone(s["paired_date_bootstrap"]["rate_m2"]["v1"]["ci95"])

    def test_duplicate_and_family_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "data/history/nba_forward_predictions.jsonl"
            path.parent.mkdir(parents=True)
            with path.open("w") as handle:
                for r in (self.forecast, {**self.forecast, "sportsbook_key": "draftkings"},
                          {**self.forecast, "model_family_id": "other"}):
                    handle.write(json.dumps(r) + "\n")
            rows, counts = collect(root, "2026-12-14", "2026-12-14", "epoch", "family")
            self.assertEqual(rows, [])
            self.assertEqual(counts, {"candidate_rows": 2, "AMBIGUOUS_FORECAST": 2})

    def test_discovery_and_prospective_cannot_mix(self):
        with self.assertRaises(ValueError):
            audit(Path("."), "2026-12-16", "2026-12-17", "epoch", "family")


if __name__ == "__main__":
    unittest.main()
