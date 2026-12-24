import copy
import unittest
from datetime import datetime, timezone

from in_game_injury_diagnostics import analyze

DAY = "2026-12-11"
TIP = "2026-12-12T01:00:00Z"
GENERATED = "2026-12-11T23:51:34Z"
NOW = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)


def fixtures():
    p = {"date": DAY, "generated": GENERATED, "games": [
        {"home": {"name": "Boston Celtics"}, "away": {"name": "San Antonio Spurs"}, "tip": TIP,
         "props": [{"player": "De'Aaron Fox", "team": "San Antonio Spurs", "proj_min": 34.4, "shadow_stabilized_minutes": 33.5},
                   {"player": "Other Player", "team": "Boston Celtics", "proj_min": 30, "shadow_stabilized_minutes": 29}]}]}
    scores = [{"game_date": DAY, "game_id": "123", "is_final": "True", "home_team": "Boston Celtics", "away_team": "San Antonio Spurs"}]
    boxes = [{"game_date": DAY, "game_id": "123", "home_away": "away", "player_name": "De'Aaron Fox", "player_id": "456", "minutes": "20", "did_not_play": "False"},
             {"game_date": DAY, "game_id": "123", "home_away": "home", "player_name": "Other Player", "player_id": "789", "minutes": "20", "did_not_play": "False"}]
    events = [{"date": DAY, "game_id": "123", "player_id": "456", "player": "De'Aaron Fox", "team": "San Antonio Spurs", "cause": "IN_GAME_INJURY_EXIT", "verification": "MANUALLY_VERIFIED",
               "observed_at_utc": "2026-12-12T03:27:39Z", "source_url": "https://example.com/injury-report"}]
    bets = [{"date": DAY, "market": "PROP", "decision": "BET", "game": "San Antonio Spurs @ Boston Celtics", "player": name,
             "prediction_generated_at_utc": GENERATED, "execution_snapshot_id": str(i), "odds": -110, "outcome": outcome}
            for i, (name, outcome) in enumerate([("De'Aaron Fox", "LOSS"), ("Other Player", "WIN")])]
    return p, scores, boxes, events, bets


class InjuryDiagnosticsTests(unittest.TestCase):
    def test_documented_exit_and_unexplained_shortfall(self):
        args = fixtures()
        original = copy.deepcopy(args)
        r = analyze(*args, now=NOW)
        self.assertEqual(r["status"], "REVIEWED")
        self.assertEqual(r["cause_counts"], {"IN_GAME_INJURY_EXIT": 1, "UNANNOTATED": 1})
        self.assertEqual(r["cohorts"]["all"]["minutes_mae"], 12.2)
        self.assertEqual(r["cohorts"]["excluding_documented_injury_exits"]["minutes_mae"], 10)
        self.assertTrue(r["players"][1]["large_shortfall"])
        self.assertEqual(args, original)

    def test_never_remove_settled_loss(self):
        r = analyze(*fixtures(), now=NOW)["settlements"]
        self.assertEqual(r["full_execution_card"]["outcomes"], {"LOSS": 1, "WIN": 1})
        self.assertAlmostEqual(r["full_execution_card"]["net_units_flat"], -0.090909)
        self.assertEqual(r["documented_injury_exit_subset"]["net_units_flat"], -1)

    def test_annotation_identity_and_future_fail_closed(self):
        for field, value in [("player_id", "999"), ("team", "Boston Celtics"), ("observed_at_utc", "2026-12-12T13:00:00Z"), ("cause", "UNKNOWN"), ("verification", "GUESS")]:
            args = fixtures()
            args[3][0][field] = value
            self.assertEqual(analyze(*args, now=NOW)["cohorts"]["documented_injury_exits"]["players"], 0)

    def test_duplicate_and_missing_shadow(self):
        args = fixtures()
        args[0]["games"][0]["props"][0].pop("shadow_stabilized_minutes")
        args[3].append(copy.deepcopy(args[3][0]))
        r = analyze(*args, now=NOW)
        self.assertEqual(r["cohorts"]["all"]["paired_players"], 1)
        self.assertEqual(r["cause_counts"], {"UNANNOTATED": 2})
        args[2].append(copy.deepcopy(args[2][0]))
        self.assertEqual(analyze(*args, now=NOW)["cohorts"]["all"]["players"], 1)

    def test_wrong_forecast_execution_excluded_and_void_retained(self):
        args = fixtures()
        args[4][0]["outcome"] = "VOID"
        args[4].append({**args[4][0], "execution_snapshot_id": "other", "prediction_generated_at_utc": "2026-12-11T14:00:00Z"})
        r = analyze(*args, now=NOW)["settlements"]["full_execution_card"]
        self.assertEqual(r["outcomes"], {"VOID": 1, "WIN": 1})
        self.assertEqual(r["priced_settled"], 1)

    def test_dnp_and_late_forecast(self):
        args = fixtures()
        args[2][0]["did_not_play"] = "True"
        self.assertEqual(analyze(*args, now=NOW)["cohorts"]["all"]["players"], 1)
        args[0]["generated"] = TIP
        self.assertEqual(analyze(*args, now=NOW)["status"], "AWAITING_MATCHED_FINALS")


if __name__ == "__main__":
    unittest.main()
