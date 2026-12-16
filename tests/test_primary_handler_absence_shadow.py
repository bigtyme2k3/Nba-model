import unittest
from datetime import date, timedelta

from research.primary_handler_absence_shadow import History, forecast_row, grade, paired_bootstrap


def box(day, gid, player, pid, ast, minutes=30, absent=False, team="Spurs"):
    return dict(game_date=day, game_id=gid, player_name=player, player_id=pid, team_location="San Antonio",
                team_name=team, ast=str(ast), minutes=str(minutes), did_not_play=str(absent), home_away="away")


class PrimaryHandlerTest(unittest.TestCase):
    def setUp(self):
        self.day = "2026-12-15"
        self.forecast = dict(date=self.day, player="Recipient", game="San Antonio Spurs @ Cleveland Cavaliers",
                             vacancy_sources="Leader", prediction_generated_at_utc="2026-12-15T15:00:00Z",
                             commence_time="2026-12-16T00:00:00Z", projected_minutes=30, projection=4, v2_projection=4.2,
                             market="PROP", stat="AST", line=4.5, odds=-110, sportsbook_key="draftkings",
                             decision="PASS", outcome="WIN", side="OVER", actual=6, graded_at_utc="2026-12-16T09:00:00Z")
        self.hist = []
        for i in range(8):
            day = (date.fromisoformat("2026-12-01") + timedelta(days=i)).isoformat()
            self.hist += [box(day, f"g{i}", "Recipient", "r", 6 if i >= 6 else 3),
                          box(day, f"g{i}", "Leader", "lead", 8 if i < 6 else 0, minutes=30 if i < 6 else 0, absent=i >= 6)]

    def test_primary_proxy_and_shrinkage(self):
        x, reason = History(self.hist).features(self.forecast)
        self.assertIsNone(reason)
        self.assertEqual(x["leader_id"], "lead")
        self.assertTrue(x["supported"])
        self.assertEqual(x["without_games"], 2)
        self.assertEqual(x["with_games"], 6)
        self.assertAlmostEqual(x["rate"], 30/240)
        self.assertAlmostEqual(x["absence_rate"], (12+180*30/240)/(60+180))

    def test_no_target_or_yesterday_in_history(self):
        base, _ = History(self.hist).features(self.forecast)
        future = [box("2026-12-14", "late", "Leader", "lead", 99), box(self.day, "target", "Recipient", "r", 99)]
        newer, _ = History(self.hist + future).features(self.forecast)
        self.assertEqual(base, newer)

    def test_missing_donor_is_not_dnp(self):
        h = [b for b in self.hist if not (b["player_id"] == "lead" and b["did_not_play"] == "True")]
        x, reason = History(h).features(self.forecast)
        self.assertIsNone(reason)
        self.assertFalse(x["supported"])
        self.assertEqual(x["without_minutes"], 0)
        self.assertIsNone(x["absence_rate"])

    def test_other_or_blank_vacancy(self):
        for vacancy in ("", "Other"):
            _, reason = History(self.hist).features(dict(self.forecast, vacancy_sources=vacancy))
            self.assertEqual(reason, "OTHER_OR_NO_RECORDED_PRIMARY_VACANCY")

    def test_ambiguous_primary(self):
        h = [dict(b, ast="8") if b["player_id"] == "r" else b for b in self.hist]
        _, reason = History(h).features(self.forecast)
        self.assertEqual(reason, "NO_CLEAR_ASSIST_LEADER")

    def test_early_or_late_forecast_rejected(self):
        for gen in ("2026-12-14T01:00:00Z", "2026-12-16T01:00:00Z"):
            self.assertEqual(History(self.hist).features(dict(self.forecast, prediction_generated_at_utc=gen))[1], "INVALID_PRETIP")

    def test_grade_only_checks_donor_after_projection(self):
        row, reason = forecast_row(self.forecast, History(self.hist))
        self.assertIsNone(reason)
        b = box(self.day, "target", "Recipient", "r", 6)
        from minutes_calibration import game_key
        key = game_key(self.forecast["game"], self.forecast["player"])
        r, reason = grade(self.forecast, row, {key:b}, {"target":{}}, [b])
        self.assertIsNone(reason)
        self.assertEqual(r["leader_final_status"], "UNKNOWN")
        donor = box(self.day, "target", "Leader", "lead", 5)
        other, _ = grade(self.forecast, row, {key:b}, {"target":{}}, [b, donor])
        self.assertEqual(other["leader_final_status"], "PLAYED")
        self.assertEqual(r["predictions"], other["predictions"])

    def test_clustered_interval_does_not_fake_single_date(self):
        r = {"date": self.day, "actual": 3, "predictions": {"a":4,"b":5}}
        self.assertIsNone(paired_bootstrap([r], "a", "b"))
        m = paired_bootstrap([r, dict(r,date="2026-12-14")], "a", "b")
        self.assertEqual(m["delta_mae"], -1)


if __name__ == "__main__":
    unittest.main()
