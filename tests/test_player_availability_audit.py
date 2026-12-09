import csv
import gzip
import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from player_availability_audit import (audit_day, choose, outcome, prior_index,
                                       resolve, schedule, snapshot, stamp, status)

DAY = date(2026, 12, 7)
TIP = stamp("2026-12-08T00:00:00Z")


def log(p, name, t="Miami Heat", d="2026-12-06"):
    return dict(player_id=p, player=name, team=t, game_date=d, actual_minutes="20",
                did_not_play="False")


def injury(name, p="", t="", raw="Day-To-Day", taken="2026-12-07T22:00:00Z"):
    return dict(player=name, player_id=p, team=t, status=raw, severity="QUESTIONABLE",
                scraped_at=taken, game_date=DAY.isoformat(), source="espn_league")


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
        self.assertEqual(resolve(injury("Player A"), index, DAY)[1], "STALE_OR_AMBIGUOUS_TEAM")
        self.assertEqual(resolve(injury("Player B", t="Indiana Pacers"), index, DAY)[1], "TEAM_CONFLICT")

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

    def test_end_to_end_without_writes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "data/raw"
            write_csv(raw / ("injuries_" + DAY.isoformat() + ".csv"),
                      [injury("Player A"), injury("Player B", raw="Out"), injury("Player C", raw="Out")])
            write_csv(raw / ("result_player_box_" + DAY.isoformat() + ".csv"),
                      [dict(player_id="1", team_abbr="MIA", minutes="20", did_not_play="False"),
                       dict(player_id="2", team_abbr="MIA", minutes="0", did_not_play="True")])
            ex = root / "data/tracking/execution_daily" / (DAY.isoformat() + ".json")
            ex.parent.mkdir(parents=True)
            ex.write_text(json.dumps({"rows": [dict(date=DAY.isoformat(),
                         game="Miami Heat @ Indiana Pacers", commence_time=TIP.isoformat(),
                         prediction_generated_at_utc="2026-12-07T23:30:00Z")]}))
            before = sorted(root.rglob("*"))
            report = audit_day(root, DAY, [log("1", "Player A"), log("2", "Player B"), log("3", "Player C")])
            self.assertEqual(len(report["games"]), 2)
            for g in report["games"]:
                self.assertEqual({r["outcome"] for r in g["counts"]},
                                 {"PLAYED", "DNP", "UNKNOWN_BOX_MATCH"})
            self.assertEqual(sorted(root.rglob("*")), before)


if __name__ == "__main__":
    unittest.main()
