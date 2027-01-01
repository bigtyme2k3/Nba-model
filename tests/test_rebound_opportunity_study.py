import csv
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from research.rebound_opportunity_study import (
    History, grade, grade_identity, incremental_rows, paired_ci, run,
    select_forecasts,
)

DAY = "2026-12-25"
DATES = [f"2026-12-{i:02d}" for i in range(1, 6)]


def fixtures():
    teams, players = [], []
    for d in DATES:
        for name, tid, o, dr in (("Alpha Aces", "1", 40., 50.),
                                  ("Beta Bears", "2", 60., 30.)):
            teams.append(dict(game_date=d, team_id=tid, team=name,
                              game_minutes=48., player_context_complete=1,
                              oreb_chances=o, dreb_chances=dr))
        players.append(dict(game_date=d, team_id="1", team="Alpha Aces",
                            player_id="10", player="José Player", position="F", minutes=24.,
                            oreb=2., dreb=4., reb=6., oreb_chances_on_est=20.,
                            dreb_chances_on_est=20.))
    return teams, players


def forecast(**kwargs):
    r = dict(date=DAY, market="PROP", stat="REB", player="Jose Player",
             game="Alpha Aces @ Beta Bears", projection=6.5, projected_minutes=24.,
             prediction_generated_at_utc="2026-12-25T16:30:00Z",
             commence_time="2026-12-25T17:00:00Z")
    return {**r, **kwargs}


class ReboundStudyTests(unittest.TestCase):
    def test_expected_offensive_defensive_opportunity_math(self):
        history = History(*fixtures())
        features, reason = history.features(DAY, "Alpha Aces @ Beta Bears", "Jose Player", 24.)
        self.assertIsNone(reason)
        self.assertAlmostEqual(features["off_share"], .1)
        self.assertAlmostEqual(features["def_share"], .2)
        self.assertAlmostEqual(features["expected_off_per_min"], 35/48)
        self.assertAlmostEqual(features["expected_def_per_min"], 55/48)
        self.assertAlmostEqual(features["prior_rate"], 6.)
        self.assertAlmostEqual(features["opportunity"], 7.25)

    def test_same_day_and_future_rows_cannot_change_features_or_identity(self):
        teams, players = fixtures()
        before, _ = History(teams, players).features(DAY, "Alpha Aces @ Beta Bears", "Jose Player", 24.)
        for d in (DAY, "2026-12-26"):
            teams.append({**teams[0], "game_date": d, "oreb_chances": 10000., "team_id": "99"})
            players.append({**players[0], "game_date": d, "player_id": "99", "reb": 10000.})
        after, reason = History(teams, players).features(DAY, "Alpha Aces @ Beta Bears", "Jose Player", 24.)
        self.assertIsNone(reason)
        self.assertEqual(before, after)

    def test_invalid_recent_team_context_fails_closed(self):
        teams, players = fixtures()
        teams[-1]["player_context_complete"] = 0
        got, reason = History(teams, players).features(DAY, "Alpha Aces @ Beta Bears", "Jose Player", 24.)
        self.assertIsNone(got)
        self.assertEqual(reason, "missing_team_opportunity_context")

    def test_missing_player_exposure_and_ambiguous_id(self):
        teams, players = fixtures()
        players[0]["oreb_chances_on_est"] = None
        self.assertEqual(History(teams, players).features(DAY, "Alpha Aces @ Beta Bears", "Jose Player", 24.)[1],
                         "missing_player_opportunity_context")
        players.append({**players[1], "player_id": "20"})
        self.assertEqual(History(teams, players).features(DAY, "Alpha Aces @ Beta Bears", "Jose Player", 24.)[1],
                         "unknown_or_ambiguous_prior_player")

    def test_ambiguous_team_day_fails_closed(self):
        teams, players = fixtures()
        teams.append(dict(teams[-1]))
        self.assertEqual(History(teams, players).features(DAY, "Alpha Aces @ Beta Bears", "Jose Player", 24.)[1],
                         "missing_team_opportunity_context")

    def test_no_same_day_transfer_guess(self):
        teams, players = fixtures()
        players.append({**players[0], "game_date": "2026-12-22", "team_id": "3", "team": "Gamma Giants"})
        self.assertEqual(History(teams, players).features(DAY, "Alpha Aces @ Beta Bears", "Jose Player", 24.)[1],
                         "prior_team_not_in_matchup")

    def test_archive_dedup_pre_tip_only_and_latest_conflict(self):
        rows = [forecast(projection=5.),
                forecast(execution_generated_at_utc="2026-12-25T16:45:00Z", projection=7.),
                forecast(execution_generated_at_utc="2026-12-25T17:01:00Z", projection=99.),
                forecast(execution_generated_at_utc="bad", projection=99.)]
        chosen, counts = select_forecasts(rows, DAY)
        self.assertEqual(len(chosen), 1)
        self.assertEqual(next(iter(chosen.values()))["projection"], 7.)
        self.assertEqual(counts["invalid_timestamp_or_identity"], 2)
        rows.append(forecast(execution_generated_at_utc="2026-12-25T16:45:00Z", projection=8.))
        chosen, counts = select_forecasts(rows, DAY)
        self.assertFalse(chosen)
        self.assertEqual(counts["conflicting_latest_snapshot"], 1)

    def test_grade_and_identity_are_separate(self):
        actual = {"player_id": "10", "team_location": "Alpha", "team_name": "Aces",
                  "minutes": "24", "reb": "7", "did_not_play": "False"}
        self.assertEqual(grade(actual), (7., None))
        self.assertEqual(grade({**actual, "did_not_play": "True"})[1], "dnp_or_zero_minutes")
        self.assertEqual(grade({**actual, "reb": ""})[1], "invalid_actual")
        self.assertTrue(grade_identity({"player_id": "10", "team": "alphaaces"}, actual))
        self.assertFalse(grade_identity({"player_id": "10", "team": "betabears"}, actual))

    def test_incremental_no_mutation_or_zero_denominator(self):
        rows = [{"v1": 6.5, "prior_rate": 6., "opportunity": 7.25},
                {"v1": 3., "prior_rate": 0., "opportunity": 0.}]
        out = incremental_rows(rows)
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(out[0]["v1_context"], 6.5*7.25/6.)
        self.assertNotIn("v1_context", rows[0])

    def test_date_bootstrap_pairs_and_is_deterministic(self):
        rows = [{"date": f"2026-12-{d:02d}", "actual": 5., "v1": 6., "opportunity": 5.}
                for d in (1, 2, 3)]
        got = paired_ci(rows, "opportunity", "v1")
        self.assertEqual(got["difference"], -1.)
        self.assertEqual(got["ci95"], [-1., -1.])
        self.assertEqual(got, paired_ci(rows, "opportunity", "v1"))

    def test_run_integration_read_only_and_small_sample_gate(self):
        teams, players = fixtures()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root/"w.sqlite"
            raw = root/"data/raw"
            execution = root/"data/tracking/execution_daily"
            raw.mkdir(parents=True)
            execution.mkdir(parents=True)
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE metadata (key TEXT, value TEXT)")
            con.executemany("INSERT INTO metadata VALUES (?,?)",
                            [("version", "NBA_METRICS_WAREHOUSE_V1_TEST"),
                             ("as_of_exclusive", "2026-12-26")])
            for table, rows in (("team_game", teams), ("player_game", players)):
                keys = tuple(rows[0]) + ("season", "phase")
                con.execute(f"CREATE TABLE {table} ({','.join(keys)})")
                con.executemany(f"INSERT INTO {table} VALUES ({','.join('?' for _ in keys)})",
                                [tuple(r.values())+(2026,"regular") for r in rows])
            con.commit()
            con.close()
            (execution/f"{DAY}.json").write_text(json.dumps({"rows": [forecast()]}))
            (raw/"espn_current_schedule_2026.csv").write_text(
                f"game_id,game_date,season,season_type\n123,{DAY},2026,2\n")
            a = dict(game_id="123", game_date=DAY, team_location="Alpha", team_name="Aces",
                     home_away="away", player_name="Jose Player", player_id="10", minutes="24",
                     reb="7", did_not_play="False")
            b = {**a, "team_location": "Beta", "team_name": "Bears", "home_away": "home",
                 "player_name": "Other Player", "player_id": "20"}
            with (raw/f"result_player_box_{DAY}.csv").open("w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=a.keys())
                writer.writeheader()
                writer.writerows([a,b])
            before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in root.rglob("*") if p.is_file()}
            report = run(root, db, DAY, DAY)
            self.assertEqual(report["period"], "PROSPECTIVE")
            self.assertEqual(report["matched"]["n"], 1)
            self.assertFalse(report["eligible_for_review_only"])
            self.assertFalse(report["incremental_eligible_for_review_only"])
            self.assertAlmostEqual(report["matched"]["metrics"]["opportunity"]["mae"], .25)
            after = {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in root.rglob("*") if p.is_file()}
            self.assertEqual(before, after)
            with self.assertRaises(ValueError):
                run(root, db, "2026-12-24", DAY)
            (raw/"espn_current_schedule_2026.csv").write_text(
                f"game_id,game_date,season,season_type\n123,{DAY},2026,3\n")
            nonregular = run(root, db, DAY, DAY)
            self.assertEqual(nonregular["matched"]["n"], 0)
            self.assertEqual(nonregular["totals"]["unknown_or_nonregular_schedule"], 1)


if __name__ == "__main__":
    unittest.main()
