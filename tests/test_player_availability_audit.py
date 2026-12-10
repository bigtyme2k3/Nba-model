import contextlib
import csv
import io
import gzip
import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from player_availability_audit import (audit_day, choose, main, outcome, outcome_coverage,
                                       prior_index, resolve, return_timing, run, schedule,
                                       snapshot, stamp, status)

DAY = date(2026, 12, 7)
TIP = stamp("2026-12-08T00:00:00Z")


def log(p, name, t="Miami Heat", d="2026-12-06"):
    return dict(player_id=p, player=name, team=t, game_date=d, actual_minutes="20",
                did_not_play="False")


def injury(name, p="", t="", raw="Day-To-Day", taken="2026-12-07T22:00:00Z", back=""):
    return dict(player=name, player_id=p, team=t, status=raw, severity="QUESTIONABLE",
                scraped_at=taken, game_date=DAY.isoformat(), source="espn_league", return_date=back)


def write_csv(path, data, compressed=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    opener = gzip.open if compressed else open
    with opener(path, "wt", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(data[0]))
        w.writeheader()
        w.writerows(data)


class AvailabilityAuditTests(unittest.TestCase):
    def test_status_and_aware_timestamp(self):
        self.assertEqual(status(injury("Player")), "DAY_TO_DAY")
        self.assertEqual(status(injury("Player", raw="Questionable")), "QUESTIONABLE")
        self.assertIsNone(stamp("2026-12-07T22:00:00"))

    def test_prior_only_and_ambiguous_name(self):
        index = prior_index([log("1", "Player A"),
                             log("2", "Player A", d="2026-12-05"),
                             log("3", "Future Player", d=DAY.isoformat())], DAY)
        self.assertEqual(resolve(injury("Player A"), index, DAY)[1], "AMBIGUOUS_NAME")
        self.assertEqual(resolve(injury("Player A", "1"), index, DAY)[0], ("1", "Miami Heat"))
        self.assertEqual(resolve(injury("Future Player"), index, DAY)[1], "NO_PRIOR_ID")

    def test_stale_team_and_conflict(self):
        index = prior_index([log("1", "Player A", d="2026-10-01"),
                             log("2", "Player B")], DAY)
        self.assertEqual(resolve(injury("Player A"), index, DAY)[1], "STALE_PRIOR_TEAM")
        self.assertEqual(resolve(injury("Player B", t="Indiana Pacers"), index, DAY)[1], "TEAM_CONFLICT")
        self.assertEqual(resolve(injury("Player B", t="Gotham Rogues"), index, DAY)[1], "UNKNOWN_SOURCE_TEAM")
        self.assertEqual(resolve(injury("Player B", t="Miami Heat"), index, DAY)[1], "PRIOR_UNIQUE_NAME")

    def test_two_teams_on_last_date_is_ambiguous_not_stale(self):
        index = prior_index([log("1", "Player A"), log("1", "Player A", t="Indiana Pacers")], DAY)
        self.assertEqual(resolve(injury("Player A"), index, DAY)[1], "AMBIGUOUS_PRIOR_TEAM")

    def test_return_timing(self):
        self.assertEqual(return_timing(injury("P"), DAY), "NO_RETURN_DATE")
        self.assertEqual(return_timing(injury("P", back="2026-12-07"), DAY), "RETURN_ON_GAME_DATE")
        self.assertEqual(return_timing(injury("P", back="2026-12-06"), DAY), "RETURN_BEFORE_GAME_DATE")
        self.assertEqual(return_timing(injury("P", back="2026-12-20"), DAY), "RETURN_AFTER_GAME_DATE")
        self.assertEqual(return_timing(injury("P", back="2026-12-07T23:13Z"), DAY), "RETURN_ON_GAME_DATE")
        self.assertEqual(return_timing(injury("P", back="soon"), DAY), "INVALID_RETURN_DATE")

    def test_snapshot_timing(self):
        earlier, later = [{"x": 1}], [{"x": 2}]
        snapshots = [(TIP - timedelta(minutes=90), earlier), (TIP - timedelta(minutes=5), later)]
        self.assertEqual(choose(snapshots, TIP - timedelta(minutes=15))[0][1], earlier)
        self.assertEqual(choose(snapshots, TIP - timedelta(minutes=100))[1], "NO_TIMELY_SNAPSHOT")
        self.assertEqual(choose([(TIP - timedelta(hours=26), earlier)], TIP)[1], "NO_TIMELY_SNAPSHOT")
        self.assertEqual(choose([(TIP, earlier), (TIP, later)], TIP)[1], "CONFLICTING_SNAPSHOTS")

    def test_snapshot_respects_row_timestamp(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "injuries_20261207T220000Z.csv.gz"
            write_csv(p, [injury("Player A", taken="2026-12-07T22:00:00.500000Z")], True)
            self.assertEqual(snapshot(p, DAY)[0], stamp("2026-12-07T22:00:00.500000Z"))

    def test_archive_suffix_name_is_accepted(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "injuries_20261207T220000Z_1.csv.gz"
            write_csv(p, [injury("Player A")], True)
            self.assertEqual(snapshot(p, DAY)[0], stamp("2026-12-07T22:00:00Z"))
            bad = Path(tmp) / "injuries_latest.csv.gz"
            write_csv(bad, [injury("Player A")], True)
            with self.assertRaises(ValueError):
                snapshot(bad, DAY)

    def test_identical_tied_snapshots_are_one_observation(self):
        same = [{"x": 1}]
        chosen, status_ = choose([(TIP, same), (TIP, list(same))], TIP)
        self.assertEqual((chosen[1], status_), (same, "TIMELY_SNAPSHOT"))

    def test_outcome_coverage(self):
        counts = [dict(horizon=15, status="OUT", outcome="PLAYED", n=1),
                  dict(horizon=15, status="OUT", outcome="DNP", n=3),
                  dict(horizon=15, status="OUT", outcome="UNKNOWN_BOX_MATCH", n=6)]
        row = outcome_coverage(counts)[0]
        self.assertEqual((row["records"], row["played"], row["dnp"], row["unknown"]), (10, 1, 3, 6))
        self.assertAlmostEqual(row["labelled_share"], 0.4)

    def test_missing_box_is_not_dnp(self):
        self.assertEqual(outcome([]), "UNKNOWN_BOX_MATCH")
        self.assertEqual(outcome([{"minutes": "0", "did_not_play": "False"}]), "UNKNOWN_BOX_STATUS")
        self.assertEqual(outcome([{"minutes": "", "did_not_play": "True"}]), "DNP")
        self.assertEqual(outcome([{"minutes": "20", "did_not_play": "False"}]), "PLAYED")
        self.assertEqual(outcome([{"minutes": "20", "did_not_play": "True"}]), "UNKNOWN_BOX_STATUS")

    def test_schedule_excludes_posttip_records(self):
        row = dict(date=DAY.isoformat(), game="Miami Heat @ Indiana Pacers",
                   commence_time=TIP.isoformat(), prediction_generated_at_utc=TIP.isoformat())
        self.assertEqual(schedule([row], DAY), {})
        row["prediction_generated_at_utc"] = (TIP - timedelta(minutes=30)).isoformat()
        self.assertEqual(len(schedule([row], DAY)), 1)

    @staticmethod
    def slate(root, injuries, games=(("Miami Heat @ Indiana Pacers", TIP),), archive=None):
        raw = root / "data/raw"
        write_csv(raw / ("injuries_" + DAY.isoformat() + ".csv"), injuries)
        for name, data in (archive or {}).items():
            write_csv(raw / "injury_snapshots" / DAY.isoformat() / name, data, True)
        write_csv(raw / ("result_player_box_" + DAY.isoformat() + ".csv"),
                  [dict(player_id="1", team_abbr="MIA", minutes="20", did_not_play="False"),
                   dict(player_id="2", team_abbr="MIA", minutes="0", did_not_play="True"),
                   dict(player_id="4", team_abbr="IND", minutes="25", did_not_play="False")])
        ex = root / "data/tracking/execution_daily" / (DAY.isoformat() + ".json")
        ex.parent.mkdir(parents=True, exist_ok=True)
        ex.write_text(json.dumps({"rows": [dict(date=DAY.isoformat(), game=g, commence_time=tip.isoformat(),
                                                prediction_generated_at_utc=(tip - timedelta(minutes=30)).isoformat())
                                           for g, tip in games]}))
        logs = [log("1", "Player A"), log("2", "Player B"), log("3", "Player C"),
                log("4", "Player D", t="Indiana Pacers"), log("9", "Long Gone", d="2026-10-01")]
        write_csv(root / "data/processed/player_logs.csv", logs)
        return logs

    def test_end_to_end_without_writes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            logs = self.slate(root, [injury("Player A"), injury("Player B", raw="Out"),
                                     injury("Player C", raw="Out")])
            before = sorted(root.rglob("*"))
            report = audit_day(root, DAY, logs)
            self.assertEqual(len(report["games"]), 2)
            for g in report["games"]:
                self.assertEqual({r["outcome"] for r in g["counts"]},
                                 {"PLAYED", "DNP", "UNKNOWN_BOX_MATCH"})
            self.assertEqual(sorted(root.rglob("*")), before)

    def test_out_with_same_day_return_is_kept_apart(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            logs = self.slate(root, [injury("Player D", raw="Out", back=DAY.isoformat()),
                                     injury("Player B", raw="Out", back="2026-12-20")])
            report = audit_day(root, DAY, logs)
            game = report["games"][0]
            got = {(r["status"], r["return_timing"], r["outcome"]) for r in game["counts"]}
            self.assertEqual(got, {("OUT", "RETURN_ON_GAME_DATE", "PLAYED"),
                                   ("OUT", "RETURN_AFTER_GAME_DATE", "DNP")})
            rec = {r["player"]: r for r in report["records"] if r["horizon"] == 15}
            self.assertEqual((rec["Player D"]["box_minutes"], rec["Player D"]["return_date"]), (25.0, "2026-12-07"))

    def test_identity_counted_once_per_snapshot_across_games(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            games = (("Miami Heat @ Indiana Pacers", TIP),
                     ("Boston Celtics @ New York Knicks", TIP + timedelta(minutes=30)))
            logs = self.slate(root, [injury("Player A"), injury("Long Gone", raw="Out"),
                                     injury("Nobody Known", raw="Out")], games)
            report = audit_day(root, DAY, logs)
            self.assertEqual(len(report["games"]), 4)       # 2 games x 2 horizons, one snapshot
            self.assertEqual(report["identity_exclusions"], {"STALE_PRIOR_TEAM": 1, "NO_PRIOR_ID": 1})
            self.assertEqual(report["identity_resolved"], {"PRIOR_UNIQUE_NAME": 1})

    def test_archive_and_daily_tie_resolve_to_one_snapshot(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = [injury("Player A", taken="2026-12-07T22:00:00Z")]
            logs = self.slate(root, data, archive={"injuries_20261207T220000Z.csv.gz": data})
            report = audit_day(root, DAY, logs)
            self.assertEqual(len(report["snapshot_quality"]), 2)
            self.assertTrue(all(g["coverage"] == "TIMELY_SNAPSHOT" for g in report["games"]))

    def test_run_summary_and_rows_out(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.slate(root, [injury("Player D", raw="Out", back=DAY.isoformat())])
            report = run(DAY, DAY, root)
            self.assertEqual(report["games_with_same_snapshot_at_both_horizons"], 1)
            self.assertEqual(report["identity_resolution_per_chosen_snapshot"]["resolved"],
                             {"PRIOR_UNIQUE_NAME": 1})
            self.assertEqual({r["return_timing"] for r in report["counts"]}, {"RETURN_ON_GAME_DATE"})
            out = root / "records.csv"
            before = sorted(root.rglob("*"))
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                main(["--start", DAY.isoformat(), "--end", DAY.isoformat(), "--root", str(root)])
            self.assertNotIn('"player":', buf.getvalue())      # per-record rows only on request
            self.assertEqual(sorted(root.rglob("*")), before)           # nothing written by default
            with contextlib.redirect_stdout(io.StringIO()):
                main(["--start", DAY.isoformat(), "--end", DAY.isoformat(), "--root", str(root),
                      "--rows-out", str(out)])
            with open(out, newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 2)                                # one record per horizon
            self.assertEqual({r["player"] for r in rows}, {"Player D"})
            self.assertEqual(rows[0]["outcome"], "PLAYED")

if __name__ == "__main__":
    unittest.main()
