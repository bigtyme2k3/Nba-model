import unittest
from datetime import datetime, timedelta, timezone

from final_availability_followup import plan_followups, wait_for_tip
from final_availability import reconcile_starters, nba_lineups
from test_final_availability import feed, TEAM

NOW = datetime(2026, 12, 11, 23, 52, tzinfo=timezone.utc)
STARTED = NOW - timedelta(minutes=2)
FINISHED = NOW - timedelta(seconds=10)
TIP = datetime(2026, 12, 12, 1, 0, tzinfo=timezone.utc)


def forecast(*tips):
    return {"date": "2026-12-11", "generated": (NOW - timedelta(minutes=1)).isoformat(),
            "games": [{"tip": t.isoformat()} for t in tips]}


class FinalFollowupTest(unittest.TestCase):
    def test_december_11_and_staggered_groups(self):
        data = forecast(TIP, TIP, TIP + timedelta(minutes=15))
        self.assertEqual(plan_followups(data, STARTED, FINISHED, NOW),
                         [{"date": "2026-12-11", "tip": t.isoformat()}
                          for t in (TIP, TIP + timedelta(minutes=15))])

    def test_stale_future_wrong_date_or_outside(self):
        data = forecast(TIP)
        for change in ({"generated": (STARTED - timedelta(seconds=1)).isoformat()},
                       {"generated": NOW.isoformat()},
                       {"date": "2026-12-12"}, {"generated": "2026-12-11T23:51:00"}):
            self.assertEqual(plan_followups({**data, **change}, STARTED, FINISHED, NOW), [])
        self.assertEqual(plan_followups(forecast(NOW + timedelta(minutes=4),
                                                NOW + timedelta(minutes=104)),
                                        STARTED, FINISHED, NOW), [])

    def test_wait_targets_thirteen_and_rechecks_clock(self):
        current = [NOW]
        def advance(seconds):
            current[0] += timedelta(seconds=seconds)
        self.assertTrue(wait_for_tip(TIP, lambda: current[0], advance))
        self.assertEqual((TIP-current[0]).total_seconds(), 13*60)
        self.assertFalse(wait_for_tip(TIP, lambda: TIP-timedelta(minutes=4), advance))
        self.assertFalse(wait_for_tip(TIP, lambda: TIP-timedelta(minutes=104), advance))
        current[0] = NOW
        def delayed(seconds):
            advance(seconds + 10*60)
        self.assertFalse(wait_for_tip(TIP, lambda: current[0], delayed))

    def test_confirmed_lineup_only_and_fail_closed_out(self):
        starters = nba_lineups(feed(), "ATL", "BOS")["home"]
        injuries = [{"name": "home player 0", "status": "QUESTIONABLE"},
                    {"name": "home player 1", "status": "OUT"},
                    {"name": "home player 3", "status": "DOUBTFUL"},
                    {"name": "home player 3", "status": "AVAILABLE"}]
        baseline = {("", "homeplayer2"): "QUESTIONABLE",
                    ("", "homeplayer4"): "OUT"}
        rows = reconcile_starters(starters, injuries, baseline, TEAM["home"])
        self.assertEqual([p["advisory_status"] for p in rows],
                         ["AVAILABLE_CONFIRMED_STARTER_REVIEW", "UNRESOLVED_OUT_CONFLICT",
                          "AVAILABLE_CONFIRMED_STARTER_REVIEW", "UNRESOLVED_DUPLICATE",
                          "UNRESOLVED_OUT_CONFLICT"])
        self.assertTrue(all(not p["model_override"] for p in rows))
        self.assertEqual(reconcile_starters(nba_lineups(feed("Expected"), "ATL", "BOS")["home"],
                                            injuries, baseline, TEAM["home"]), [])

    def test_ambiguous_blank_team_baseline_not_used(self):
        starters = nba_lineups(feed(), "ATL", "BOS")["home"]
        rows = reconcile_starters(starters, [], {("", "homeplayer0"): "OUT",
                                                   ("bostonceltics", "homeplayer0"): "OUT"}, TEAM["home"])
        self.assertIsNone(rows[0]["baseline_status"])
        self.assertEqual(rows[0]["advisory_status"], "UNRESOLVED_DUPLICATE")

    def test_duplicate_baseline_conflict_never_cleared(self):
        starters = nba_lineups(feed(), "ATL", "BOS")["home"]
        rows = reconcile_starters(starters, [{"name": "home player 0", "status": "QUESTIONABLE"}],
                                  {("atlantahawks", "homeplayer0"): "AMBIGUOUS"}, TEAM["home"])
        self.assertEqual(rows[0]["advisory_status"], "UNRESOLVED_DUPLICATE")
        self.assertFalse(rows[0]["model_override"])


if __name__ == "__main__":
    unittest.main()
