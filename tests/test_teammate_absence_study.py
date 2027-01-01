import csv
import gzip
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from research.teammate_absence_study import (
    History, Reports, paired_ci, run, select_forecasts, stamp,
    summarize_prediction,
)

DAY = "2026-12-25"
TIP = "2026-12-25T17:00:00Z"
GEN = "2026-12-25T16:30:00Z"
CUTOFF = stamp(GEN)
DONOR = {"id": "20", "name": "Donor Player", "team": "alphaaces", "abbr": "aa"}


def injury(**kwargs):
    return dict(game_date=DAY, player="Donor Player", player_id="20",
                team="Alpha Aces", status="Out", severity="OUT", is_out="True",
                source="espn_league", scraped_at="2026-12-25T16:27:59Z") | kwargs


def write_csv(path, rows, zipped=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    opener = gzip.open if zipped else open
    with opener(path, "wt", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def box(day, gid, pid, name, minutes, pts, dnp=False, away=True):
    return dict(game_date=day, game_id=gid, player_id=pid, player_name=name,
                team_location="Alpha" if away else "Beta",
                team_name="Aces" if away else "Bears", team_abbr="AA" if away else "BB",
                home_away="away" if away else "home", minutes=str(minutes),
                did_not_play=str(dnp), pts=str(pts), reb="2", ast="1", threes_made="1")


def historical_boxes():
    records, schedule = [], {}
    for i in range(1, 11):
        d, gid = f"2026-12-{i:02d}", str(i)
        absent = i > 7
        schedule[gid] = (d, True)
        records.extend([box(d, gid, "10", "Recipient Player", 24, 12 if absent else 8),
                        box(d, gid, "20", "Donor Player", 0 if absent else 30, 0 if absent else 30, absent),
                        box(d, gid, "30", "Opponent Player", 30, 12, away=False)])
    return records, schedule


def forecast(**kwargs):
    return dict(date=DAY, market="PROP", stat="PTS", game="Alpha Aces @ Beta Bears",
                player="Recipient Player", projection=8, projected_minutes=24,
                prediction_generated_at_utc=GEN, commence_time=TIP, vacancy_sources="Donor Player") | kwargs


class StudyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.raw = self.root / "data/raw"

    def snapshot(self, name, rows):
        write_csv(self.raw / "injury_snapshots" / DAY / f"injuries_{name}.csv.gz", rows, True)

    def test_latest_preforecast_only(self):
        self.snapshot("20261225T162800Z", [injury()])
        self.snapshot("20261225T163100Z", [injury(status="Available")])
        self.assertEqual(Reports(self.root).out(DAY, CUTOFF, DONOR), ("immutable", None))
        self.snapshot("20261225T162900Z", [injury(status="Questionable", is_out="False")])
        self.assertEqual(Reports(self.root).out(DAY, CUTOFF, DONOR)[1], "not_explicit_espn_out")

    def test_latest_missing_donor_does_not_fallback(self):
        self.snapshot("20261225T162800Z", [injury()])
        self.snapshot("20261225T162900Z", [injury(player="Other Player")])
        self.assertEqual(Reports(self.root).out(DAY, CUTOFF, DONOR)[1], "missing_or_ambiguous_donor_report")

    def test_reject_future_row_wrong_identity_and_duplicate_batch(self):
        self.snapshot("20261225T162800Z", [injury(scraped_at="2026-12-25T16:31:00Z")])
        self.assertEqual(Reports(self.root).out(DAY, CUTOFF, DONOR)[1], "invalid_snapshot_rows")
        self.snapshot("20261225T162900Z", [injury(player_id="21")])
        self.assertEqual(Reports(self.root).out(DAY, CUTOFF, DONOR)[1], "report_identity_conflict")
        self.snapshot("20261225T162900Z_1", [injury()])
        self.assertEqual(Reports(self.root).out(DAY, CUTOFF, DONOR)[1], "ambiguous_or_stale_snapshot")

    def test_dated_fallback_never_for_current_trigger(self):
        path = self.raw / f"injuries_{DAY}.csv"
        write_csv(path, [injury()])
        self.assertIsNone(Reports(self.root).out(DAY, CUTOFF, DONOR)[0])
        self.assertEqual(Reports(self.root).out(DAY, CUTOFF, DONOR, True), ("dated", None))
        write_csv(path, [injury(), injury(player="Other", scraped_at="2026-12-25T17:00:00Z")])
        self.assertIsNone(Reports(self.root).out(DAY, CUTOFF, DONOR, True)[0])

    def test_prior_only_donor_and_pooled_minutes(self):
        rows, schedule = historical_boxes()
        schedule["999"] = (DAY, True)
        rows += [box(DAY, "999", "10", "Recipient Player", 1, 1000),
                 box(DAY, "999", "90", "New Teammate", 48, 1000),
                 box(DAY, "999", "30", "Opponent Player", 30, 12, away=False)]
        hist = History(rows, schedule, {}, Reports(self.root))
        context, reason = hist.target_donor(DAY, forecast()["game"], "Recipient Player", "PTS")
        self.assertIsNone(reason)
        self.assertEqual(context["donor"]["id"], "20")
        profile = hist.historical_profile(DAY, "10", "alphaaces", "20", DONOR["name"], "aa", "PTS")
        self.assertEqual(profile["with_games"], 7)
        self.assertEqual(profile["without_games"], 3)
        self.assertAlmostEqual(profile["with_rate"], 8/24)
        self.assertAlmostEqual(profile["without_rate"], 12/24)
        self.assertAlmostEqual(profile["pooled_rate"], (7*8+3*12)/240)

    def test_missing_is_unknown_and_box_overrides_out(self):
        rows, schedule = historical_boxes()
        hist = History(rows, schedule, {}, Reports(self.root))
        game = {"date": DAY, "by_id": {}}
        self.assertEqual(hist.observed_status(game, DONOR, CUTOFF, True), "UNKNOWN")
        self.snapshot("20261225T162800Z", [injury()])
        hist = History(rows, schedule, {}, Reports(self.root))
        self.assertEqual(hist.observed_status(game, DONOR, CUTOFF, True), "WITHOUT_IMMUTABLE")
        game["by_id"]["20"] = box(DAY, "999", "20", DONOR["name"], 20, 8)
        self.assertEqual(hist.observed_status(game, DONOR, CUTOFF, True), "WITH")
        game["by_id"]["20"]["did_not_play"] = "True"
        self.assertEqual(hist.observed_status(game, DONOR, CUTOFF, True), "UNKNOWN")

    def test_latest_forecast_and_conflict(self):
        earlier = forecast(prediction_generated_at_utc="2026-12-25T15:00:00Z", projection=5)
        late = forecast(prediction_generated_at_utc="2026-12-25T18:00:00Z", projection=90)
        selected, counts = select_forecasts([earlier, forecast(), late], DAY)
        self.assertEqual(next(iter(selected.values()))["projection"], 8)
        self.assertEqual(counts["invalid_timestamp_or_identity"], 1)
        selected, counts = select_forecasts([earlier, forecast(), forecast(projection=9)], DAY)
        self.assertFalse(selected)
        self.assertEqual(counts["conflicting_latest_snapshot"], 1)

    def test_paired_ci_deterministic_no_small_sample_gate(self):
        rows = [{"date": f"2026-12-{i:02d}", "conditional": 2, "v1": 6,
                 "pooled": 5, "actual": 2, "observed": "WITHOUT_BOX"} for i in range(1, 15)]
        self.assertEqual(paired_ci(rows, "conditional", "v1")["ci95"], [-4, -4])
        self.assertIsNone(paired_ci([], "conditional", "v1")["ci95"])
        self.assertFalse(summarize_prediction(rows, True)["eligible_for_review_only"])
        self.assertTrue(summarize_prediction(rows*15, True)["eligible_for_review_only"])
        self.assertFalse(summarize_prediction(rows*15, False)["eligible_for_review_only"])

    def test_run_out_but_played_intent_to_forecast_and_read_only(self):
        self.snapshot("20261225T162800Z", [injury()])
        rows, schedule = historical_boxes()
        schedule["999"] = (DAY, True)
        write_csv(self.raw / "espn_current_schedule_2026.csv",
                  [dict(game_id=k, game_date=v[0], season="2026", season_type="2")
                   for k, v in schedule.items()])
        write_csv(self.raw / "espn_current_player_box_2026.csv", rows)
        write_csv(self.raw / f"result_player_box_{DAY}.csv",
                  [box(DAY, "999", "10", "Recipient Player", 24, 12),
                   box(DAY, "999", "20", "Donor Player", 12, 8),
                   box(DAY, "999", "30", "Opponent Player", 30, 12, away=False)])
        archive = self.root / "data/tracking/execution_daily" / f"{DAY}.json"
        archive.parent.mkdir(parents=True)
        archive.write_text(json.dumps({"rows": [forecast()]}))
        def hashes():
            return {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.rglob("*") if p.is_file()}
        before = hashes()
        report = run(self.root, DAY, DAY)
        p = report["by_stat"]["PTS"]["prediction"]
        self.assertEqual(report["period"], "PROSPECTIVE")
        self.assertEqual(p["n"], 1)
        self.assertEqual(p["out_but_played"], 1)
        self.assertEqual(p["metrics"]["conditional"]["mae"], 0)
        self.assertFalse(p["eligible_for_review_only"])
        self.assertEqual(before, hashes())
        with self.assertRaises(ValueError):
            run(self.root, "2026-12-24", DAY)


if __name__ == "__main__":
    unittest.main()
