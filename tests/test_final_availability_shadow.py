import copy
import unittest
from datetime import datetime, timezone

from final_availability_shadow import analyze


NOW = datetime(2026, 12, 12, 0, 48, tzinfo=timezone.utc)
TIP = "2026-12-12T01:00:00Z"
DATE = "2026-12-11"


def fixtures():
    player = {"player": "Victor Wembanyama", "team": "San Antonio Spurs",
              "injury_status": "QUESTIONABLE", "proj_min": 34.3,
              "props": {"pts": {"pred": 29.52, "line": 29.5, "odds": -117,
                                "book": "DraftKings", "availability_block": True,
                                "block_reason": "PLAYER_AVAILABILITY"},
                        "reb": {"pred": 10.86, "line": 12.5, "odds": -137,
                                "book": "DraftKings", "availability_block": True,
                                "block_reason": "UNVERIFIED_INJURY_FEED"}}}
    prediction = {"date": DATE, "generated": "2026-12-11T23:51:34Z",
                  "injury_feed": {"healthy": True}, "best_bets": [],
                  "games": [{"home": {"name": "Boston Celtics"},
                             "away": {"name": "San Antonio Spurs"}, "tip": TIP,
                             "props": [player]}]}
    starters = [{"name": name, "player_id": str(i+1), "status": "CONFIRMED"}
                for i, name in enumerate(["Victor Wembanyama", "Dylan Harper",
                                           "De'Aaron Fox", "Stephon Castle", "Devin Vassell"])]
    team = {"name": "San Antonio Spurs", "injury_status": "REPORTED",
            "lineup": {"status": "CONFIRMED", "players": starters},
            "starter_reconciliation": [{"name": "Victor Wembanyama", "nba_player_id": "1",
                "reported_status": "QUESTIONABLE", "baseline_status": "QUESTIONABLE",
                "advisory_status": "AVAILABLE_CONFIRMED_STARTER_REVIEW",
                "source": "NBA_CONFIRMED_STARTING_FIVE", "model_override": False}]}
    audit = {"date": DATE, "games": [{"tip": TIP, "checked_at_utc": "2026-12-12T00:47:00Z",
                "baseline_checked_at_utc": "2026-12-11T23:51:22Z", "source_errors": {},
                "teams": {"away": team, "home": {"name": "Boston Celtics"}}}]}
    return prediction, audit


class FinalAvailabilityShadowTest(unittest.TestCase):
    def test_replay_only_availability_gate_and_no_mutation(self):
        p, a = fixtures()
        old = copy.deepcopy((p, a))
        result = analyze(p, a, NOW)
        self.assertEqual(result["candidates"], 1)
        player = result["games"][0]["players"][0]
        self.assertEqual(player["prior_projected_minutes"], 34.3)
        self.assertEqual(player["markets"][0]["stat"], "pts")
        self.assertFalse(player["markets"][0]["eligible"])
        self.assertFalse(player["minutes_restriction_verified"])
        self.assertEqual((p, a), old)

    def test_wrong_date_stale_post_tip_and_wrong_game(self):
        for field, value in [("date", "2026-12-12"), ("checked_at_utc", "2026-12-12T00:30:00Z"),
                             ("checked_at_utc", TIP), ("tip", "2026-12-12T01:10:00Z"),
                             ("baseline_checked_at_utc", "2026-12-11T20:00:00Z")]:
            p, a = fixtures()
            (a if field == "date" else a["games"][0])[field] = value
            self.assertEqual(analyze(p, a, NOW)["candidates"], 0)

    def test_fail_closed_source_and_identity_conflicts(self):
        for field, value in [("reported_status", "OUT"), ("baseline_status", "DOUBTFUL"),
                             ("nba_player_id", "999"), ("model_override", True)]:
            p, a = fixtures()
            a["games"][0]["teams"]["away"]["starter_reconciliation"][0][field] = value
            self.assertEqual(analyze(p, a, NOW)["candidates"], 0)
        p, a = fixtures()
        a["games"][0]["source_errors"] = {"lineups": "failed"}
        self.assertEqual(analyze(p, a, NOW)["candidates"], 0)
        p, a = fixtures()
        a["games"][0]["teams"]["away"]["lineup"]["players"][0]["status"] = "EXPECTED"
        self.assertEqual(analyze(p, a, NOW)["candidates"], 0)
        p, a = fixtures()
        p["injury_feed"]["healthy"] = False
        self.assertEqual(analyze(p, a, NOW)["candidates"], 0)

    def test_retrospective_not_executable(self):
        p, a = fixtures()
        result = analyze(p, a, datetime(2026, 12, 12, 2, 0, tzinfo=timezone.utc))
        self.assertEqual(result["games"][0]["timing"], "RETROSPECTIVE")
        self.assertFalse(result["games"][0]["players"][0]["markets"][0]["eligible"])


if __name__ == "__main__":
    unittest.main()
