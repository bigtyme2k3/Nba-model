import os
import unittest
from datetime import datetime, timezone
from tempfile import TemporaryDirectory

import pandas as pd

from scrape_injuries import RAW_COLUMNS, archive_snapshot, empty_df


class InjurySnapshotArchiveTests(unittest.TestCase):
    def setUp(self):
        self.taken = datetime(2026, 12, 10, 23, 5, 7, tzinfo=timezone.utc)
        self.df = pd.DataFrame([{c: None for c in RAW_COLUMNS} | {
            "game_date": "2026-12-10", "player": "Example Player", "severity": "OUT",
            "scraped_at": "2026-12-10T23:05:01+00:00"}], columns=RAW_COLUMNS)

    def test_path_is_dated_and_stamped_and_round_trips(self):
        with TemporaryDirectory() as tmp:
            path = archive_snapshot(self.df, tmp, "2026-12-10", self.taken)
            self.assertEqual(path, os.path.join(tmp, "injury_snapshots", "2026-12-10",
                                                "injuries_20261210T230507Z.csv.gz"))
            back = pd.read_csv(path)
            self.assertEqual(list(back.columns), RAW_COLUMNS)
            self.assertEqual(back.loc[0, "player"], "Example Player")

    def test_never_overwrites(self):
        with TemporaryDirectory() as tmp:
            first = archive_snapshot(self.df, tmp, "2026-12-10", self.taken)
            second = archive_snapshot(empty_df(), tmp, "2026-12-10", self.taken)
            self.assertNotEqual(first, second)
            self.assertTrue(second.endswith("injuries_20261210T230507Z_1.csv.gz"))
            self.assertEqual(len(pd.read_csv(first)), 1)
            self.assertEqual(len(pd.read_csv(second)), 0)   # empty scrapes are kept too

    def test_stamp_is_utc(self):
        with TemporaryDirectory() as tmp:
            from zoneinfo import ZoneInfo
            local = self.taken.astimezone(ZoneInfo("America/New_York"))
            path = archive_snapshot(self.df, tmp, "2026-12-10", local)
            self.assertTrue(path.endswith("injuries_20261210T230507Z.csv.gz"))


if __name__ == "__main__":
    unittest.main()
