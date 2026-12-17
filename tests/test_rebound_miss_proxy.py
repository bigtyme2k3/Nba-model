import copy
import unittest
from datetime import date, timedelta
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research.rebound_miss_proxy import History, complete_game, forecast_row, summarize, audit


def fixture_game(day="2026-12-01", overtime=False):
    gid = day
    m = 53 if overtime else 48
    score = {"game_id": gid, "game_date": day, "status": "STATUS_FINAL",
             "away_team": "Alpha Stars", "home_team": "Beta Bears",
             "away_score": "50", "home_score": "50"}
    rows = []
    for side, location, name in [("away", "Alpha","Stars"), ("home","Beta","Bears")]:
        for i in range(5):
            rows.append({"game_id": gid, "game_date": day, "home_away": side,
                         "team_location": location, "team_name": name,
                         "player_id": side+str(i), "player_name": side+str(i),
                         "minutes": str(m), "pts":"10","fg_att":"10","fg_made":"5",
                         "reb":"8","oreb":"2","dreb":"6","did_not_play":"False"})
    return score, rows


def history_fixture():
    appearances, teams = [], []
    start = date(2026,11,25)
    # Five history appearances before Dec 1; Dec 2 and target Dec 4 excluded by lag
    for i in [0,1,2,3,4,7,9]:
        day = (start + timedelta(days=i)).isoformat()
        sc, rs = fixture_game(day)
        a, g = complete_game(sc, rs, day)
        appearances.extend(a); teams.extend(g)
    return appearances, teams


def forecast():
    return {"date":"2026-12-04", "game":"Alpha Stars @ Beta Bears","player":"away0",
            "market":"PROP","stat":"REB","decision":"PASS","side":"OVER",
            "outcome":"WIN","line":7.5,"actual":8,"odds":-110,"sportsbook_key":"fanduel",
            "projected_minutes":36,"base_projected_minutes":32,"projection":7.8,
            "v2_projection":7.7,"prediction_generated_at_utc":"2026-12-04T17:00:00Z",
            "commence_time":"2026-12-05T00:00:00Z","graded_at_utc":"2026-12-05T05:00:00Z"}


class ReboundMissProxyTests(unittest.TestCase):
    def test_complete_ot_normalizes_elapsed_time(self):
        score, rows = fixture_game(overtime=True)
        a, g = complete_game(score, rows, score["game_date"])
        self.assertEqual(g[0]["duration"],53)
        self.assertAlmostEqual(a[0]["own_miss_rate"],25/53)

    def test_reject_missing_or_duplicate_player(self):
        score, rows = fixture_game()
        self.assertIsNone(complete_game(score, rows[:-1], score["game_date"]))
        self.assertIsNone(complete_game(score, rows+[rows[0]], score["game_date"]))

    def test_reject_incomplete_shooting_invalid_misses_and_score(self):
        score, rows = fixture_game()
        for key, bad in (("fg_att",""),("fg_made","11"),("oreb","12"),("pts","99")):
            changed = copy.deepcopy(rows)
            changed[0][key] = bad
            self.assertIsNone(complete_game(score, changed, score["game_date"]))

    def test_reject_nonfinal_or_wrong_team(self):
        score, rows = fixture_game()
        self.assertIsNone(complete_game({**score,"status":"STATUS_IN_PROGRESS"}, rows, score["game_date"]))
        rows[0]["team_name"]="Wrong"
        self.assertIsNone(complete_game(score, rows, score["game_date"]))

    def test_features_use_lag_and_forecast_date_not_target(self):
        a, g = history_fixture()
        r = forecast()
        r["prediction_generated_at_utc"] = "2026-12-01T17:00:00Z"
        f, reason = History(a,g).features(r)
        self.assertIsNone(reason)
        self.assertEqual(f["cutoff"],"2026-11-29")
        self.assertEqual(f["games"],5)
        self.assertAlmostEqual(f["rate"],8/48)
        self.assertAlmostEqual(f["miss_adjusted_rate"],8/48)
        # Change future appearances and team missed-shot logs, not the history.
        for p in a:
            if p["date"] > f["cutoff"]:
                p.update(reb=90,oreb=30,dreb=60,own_miss_rate=10,opp_miss_rate=10)
        for t in g:
            if t["date"] > f["cutoff"]:
                t.update(own_misses=999,opp_misses=999)
        self.assertEqual(History(a,g).features(r)[0], f)

    def test_opponent_misses_affect_defensive_rebound_proxy(self):
        a,g = history_fixture()
        r = forecast()
        initial,_ = History(a,g).features(r)
        for t in g:
            if t["team"]=="betabears" and t["date"] <= initial["cutoff"]:
                t["own_misses"] *= 2
        changed,_ = History(a,g).features(r)
        self.assertEqual(initial["rate"],changed["rate"])
        self.assertGreater(changed["miss_adjusted_rate"],initial["miss_adjusted_rate"])

    def test_ambiguous_prior_identity_fails_closed(self):
        a,g = history_fixture()
        a.append({**a[0],"id":"another"})
        self.assertEqual(History(a,g).features(forecast())[1],"UNKNOWN_OR_AMBIGUOUS_PRIOR_PLAYER")

    def test_m2_projection_and_grade_consistency(self):
        a,g = history_fixture()
        h = History(a,g)
        r,reason = forecast_row(forecast(),h)
        self.assertIsNone(reason)
        self.assertAlmostEqual(r["predictions"]["rate_m2"],33*8/48)
        self.assertAlmostEqual(r["predictions"]["miss_proxy_m2"],33*8/48)
        self.assertEqual(forecast_row({**forecast(),"actual":9},h)[1],"ACTUAL_MISMATCH_SAME_GRADE")
        self.assertEqual(forecast_row({**forecast(),"actual":7,"outcome":"LOSS"},h)[1],"ACTUAL_MISMATCH_WOULD_FLIP")
        self.assertEqual(forecast_row({**forecast(),"actual":9,"line":8},h)[1],"ACTUAL_MISMATCH_WOULD_PUSH")
        self.assertEqual(forecast_row({**forecast(),"outcome":"LOSS"},h)[1],"STAT_OR_GRADE_MISMATCH")
        self.assertEqual(forecast_row({**forecast(),"outcome":"VOID"},h)[1],"NOT_BINARY_GRADED")
        self.assertEqual(forecast_row({**forecast(),"prediction_generated_at_utc":"2026-12-05T01:00:00Z"},h)[1],"INVALID_TIMESTAMPS")

    def test_v2_benchmark_common_only_and_empty(self):
        a,g=history_fixture()
        r,_=forecast_row(forecast(),History(a,g))
        missing={**r,"predictions":{**r["predictions"],"v2":None}}
        s=summarize([r,missing])
        self.assertEqual(s["n"],2)
        self.assertEqual(s["v2_common"]["n"],1)
        self.assertIsNone(s["paired"]["v1"]["ci95"])
        self.assertEqual(summarize([]),{"n":0})

    def test_cutoff_boundary_rejects_mixed_period(self):
        with self.assertRaises(ValueError):
            audit(Path("."),"2026-12-16","2026-12-17","epoch","family")


if __name__ == "__main__":
    unittest.main()
