import copy
import unittest

from neutral_court import venue_context, confirmed_neutral, game_sensitivity, prop_sensitivity


class NeutralCourtTests(unittest.TestCase):
    def setUp(self):
        self.site = venue_context({"neutralSite": True, "venue": {"fullName": "Hinkle Fieldhouse",
                                  "address": {"city": "Indianapolis", "state": "IN"}}})
        self.ctx = {"home_rest_days": 2, "away_rest_days": 1,
                    "home_b2b": False, "away_b2b": True,
                    "home_3in4": False, "away_3in4": True,
                    "home_game_num": 25, "away_game_num": 26,
                    "home_vac_value": 0, "away_vac_value": 19.9,
                    "home_vac_minutes": 0, "away_vac_minutes": 39.06,
                    "home_out": [], "away_out": ["Player A"],
                    "long_travel": True, "east_to_west": 0, "west_to_east": 1,
                    "season_game_num": 26, "month": 12}

    def test_explicit_boolean_only(self):
        self.assertTrue(confirmed_neutral(self.site))
        self.assertEqual(self.site["city"], "Indianapolis")
        self.assertEqual(venue_context({"neutralSite": False})["site"], "DESIGNATED_HOME")
        for value in [None, "true", "false", 1, 0]:
            self.assertEqual(venue_context({"neutralSite": value})["site"], "UNKNOWN")
        self.assertFalse(confirmed_neutral(venue_context({"venue": {"fullName": "Hinkle Fieldhouse"}})))

    def test_orientation_and_team_specific_context(self):
        calls = []
        def spread(home, away, ctx):
            calls.append((home, away, copy.deepcopy(ctx)))
            return 6 if home == "Boston" else 2
        def total(home, away, ctx):
            return 214 if home == "Boston" else 220
        original = copy.deepcopy(self.ctx)
        out = game_sensitivity("Boston", "San Antonio", self.ctx, self.site, spread, total)
        self.assertEqual(out["spread_symmetric"], 2)
        self.assertEqual(out["total_symmetric"], 217)
        self.assertEqual(out["spread_reversed_in_original_orientation"], -2)
        self.assertFalse(out["eligible"])
        self.assertEqual(self.ctx, original)
        self.assertEqual(calls[0][2]["away_rest_days"], 1)
        self.assertEqual(calls[1][:2], ("San Antonio", "Boston"))
        self.assertEqual(calls[1][2]["home_rest_days"], 1)
        self.assertTrue(calls[1][2]["home_b2b"])
        self.assertEqual(calls[1][2]["home_game_num"], 26)
        self.assertEqual(calls[1][2]["home_vac_value"], 19.9)
        self.assertEqual(calls[1][2]["home_out"], ["Player A"])
        for _, _, ctx in calls:
            for k in ("long_travel", "east_to_west", "west_to_east"):
                self.assertEqual(ctx[k], 0)

    def test_unknown_or_non_neutral_no_calls(self):
        def fail(*args):
            self.fail("Unexpected model inference")
        for site in [venue_context({}), venue_context({"neutralSite": False}),
                     {"site": "NEUTRAL", "source": "UNVERIFIED"}]:
            self.assertIsNone(game_sensitivity("A", "B", self.ctx, site, fail, fail))

    def test_missing_orientation_fails_closed(self):
        out = game_sensitivity("A", "B", self.ctx, self.site,
                               lambda h, a, c: None if h == "A" else 3,
                               lambda h, a, c: float("nan"))
        self.assertIsNone(out["spread_symmetric"])
        self.assertIsNone(out["total_symmetric"])

    def test_prop_two_binary_predictions_preserve_features(self):
        row = {"is_home": 0, "minutes": 34.3, "rest_days": 2, "usage": .27}
        calls = []
        def predict(features):
            calls.append(copy.deepcopy(features))
            return 29 if features["is_home"] else 27
        out = prop_sensitivity(row, list(row), predict)
        self.assertEqual(out["symmetric_projection"], 28)
        self.assertFalse(out["eligible"])
        self.assertEqual(row["is_home"], 0)
        self.assertEqual({c["is_home"] for c in calls}, {0, 1})
        self.assertTrue(all(c["minutes"] == 34.3 and c["rest_days"] == 2 and c["usage"] == .27 for c in calls))
        self.assertIsNone(prop_sensitivity(row, ["minutes"], predict))

    def test_prop_missing_prediction_not_averaged(self):
        self.assertIsNone(prop_sensitivity({"is_home": 1}, ["is_home"],
                          lambda r: 3 if r["is_home"] else None)["symmetric_projection"])


if __name__ == "__main__":
    unittest.main()
