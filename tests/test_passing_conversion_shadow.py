import unittest
from datetime import date, timedelta
from research.passing_conversion_shadow import replay, window


class PassingConversionShadowTest(unittest.TestCase):
    def setUp(self):
        self.day = "2026-12-15"
        self.start, self.end = window(self.day)
        self.t = dict(history_start=self.start, history_end=self.end, player_name="Test Player",
                      team_abbr="SAS", gp="5", minutes="150", ast="20", potential_ast="50")
        self.b = dict(game_date=self.day, player_id="pid", player_name="Test Player", team_abbr="SA",
                      team_location="San Antonio", team_name="Spurs", home_away="away", game_id="target",
                      did_not_play="False", minutes="30", ast="6")
        self.other = dict(self.b, player_name="Other", player_id="other", team_abbr="CLE",
                          team_location="Cleveland", team_name="Cavaliers", home_away="home")
        self.past = [dict(self.b, game_id=f"g{i}", game_date=(date.fromisoformat(self.start) + timedelta(days=i)).isoformat(),
                          ast="4") for i in range(5)]
        self.f = dict(date=self.day, market="PROP", stat="AST", player="Test Player",
                      game="San Antonio Spurs @ Cleveland Cavaliers", projection=4.5, v2_projection=5,
                      line=4.5, projected_minutes=30, prediction_generated_at_utc="2026-12-15T12:00:00Z",
                      commence_time="2026-12-16T00:00:00Z")

    def run_replay(self, t=None, past=None, target=None, forecasts=None):
        return replay([self.t] if t is None else t, self.past if past is None else past,
                      [self.b, self.other] if target is None else target, [self.f] if forecasts is None else forecasts, self.day)

    def test_discovery_only_and_math(self):
        r = self.run_replay()
        self.assertEqual(r["matched"], 1)
        p = r["rows"][0]["predictions"]
        self.assertEqual(p["raw_ast_rate"], 4)
        self.assertAlmostEqual(p["opportunity_shrunk"], 10 * 30 / 70)
        self.assertEqual(r["metrics"]["v2"]["mae"], 1)
        self.assertFalse(r["promotion_allowed"])

    def test_target_result_cannot_change_prediction(self):
        early = self.run_replay()["rows"][0]["predictions"]
        late = self.run_replay(target=[dict(self.b, ast="20", minutes="60"), self.other])["rows"][0]["predictions"]
        self.assertEqual(early, late)

    def test_coverage_mismatch_and_ambiguous_name(self):
        for case in ([dict(self.t, gp="4")], [dict(self.t, ast="19")], [dict(self.t, minutes="145")], [self.t, self.t]):
            with self.subTest(case=case):
                self.assertEqual(self.run_replay(t=case)["matched"], 0)

    def test_lag_and_invalid_tracking_window(self):
        self.assertEqual((self.start, self.end), ("2026-12-01", "2026-12-13"))
        self.assertEqual(self.run_replay(t=[dict(self.t, history_end="2026-12-14")])["matched"], 0)
        with self.assertRaises(ValueError):
            self.run_replay(past=self.past + [dict(self.b, game_date="2026-12-14")])

    def test_thresholds(self):
        r = self.run_replay(t=[dict(self.t, gp="4", minutes="120", ast="16")], past=self.past[:-1])
        self.assertEqual(r["skips"]["insufficient_history"], 1)
        self.assertEqual(self.run_replay(t=[dict(self.t, pot="1", potential_ast="1")])["matched"], 0)

    def test_pretip_and_ambiguous_forecast(self):
        self.assertEqual(self.run_replay(forecasts=[dict(self.f, prediction_generated_at_utc="2026-12-16T00:00Z")])["matched"], 0)
        self.assertEqual(self.run_replay(forecasts=[self.f, self.f])["matched"], 0)
        self.assertEqual(self.run_replay(forecasts=[dict(self.f, prediction_generated_at_utc="2026-12-12T12:00Z")])["matched"], 0)

    def test_wrong_target_identity(self):
        self.assertEqual(self.run_replay(target=[dict(self.b, player_id="different"), self.other])["matched"], 0)


if __name__ == "__main__":
    unittest.main()
