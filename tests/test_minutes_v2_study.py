import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from minutes_v2_study import date_block_bootstrap, eligible, metrics, projection, run


class MinutesV2Tests(unittest.TestCase):
    def setUp(self):
        self.row = {"base": 28, "projected": 36, "actual": 30,
                    "status": "MATCHED", "role": "STARTER"}

    def test_weight_endpoints(self):
        self.assertEqual(projection(self.row, 0), 28)
        self.assertEqual(projection(self.row, .25), 30)
        self.assertEqual(projection(self.row, 1), 36)

    def test_metrics_same_sample(self):
        self.assertEqual(metrics([self.row], .25)["mae"], 0)
        self.assertEqual(metrics([self.row], 1)["bias"], 6)
        self.assertIsNone(metrics([], .25)["mae"])

    def test_invalid_coverage(self):
        self.assertEqual(eligible([self.row, dict(self.row, status="DNP"),
                                   dict(self.row, base=None), dict(self.row, actual=0),
                                   dict(self.row, projected=float("nan"))]), [self.row])

    def test_no_mixed_periods(self):
        with self.assertRaises(ValueError):
            run(date(2026, 12, 8), date(2026, 12, 9))

    def test_bootstrap_needs_two_dates(self):
        rows = [dict(self.row, date="2026-12-09")]
        self.assertEqual(date_block_bootstrap(rows, .25, 1)["status"], "INSUFFICIENT_DATES")

    def test_bootstrap_paired_and_deterministic(self):
        # Candidate (.25 -> 30) is exact on every date; V1 (36) misses by 6.
        rows = [dict(self.row, date=d) for d in ("2026-12-09", "2026-12-10", "2026-12-11")]
        result = date_block_bootstrap(rows, .25, 1, draws=200)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["mae_diff"], -6)
        self.assertEqual(result["ci95"], [-6, -6])
        self.assertEqual(result["share_candidate_better"], 1)
        self.assertEqual(result, date_block_bootstrap(rows, .25, 1, draws=200))

    def test_bootstrap_keeps_dates_whole(self):
        # One date favours the candidate by 6 on 3 rows; another favours the control by 2 on 1 row.
        good = [dict(self.row, date="2026-12-09") for _ in range(3)]
        bad = [dict(self.row, date="2026-12-10", actual=36)]
        result = date_block_bootstrap(good + bad, .25, 1, draws=500)
        self.assertAlmostEqual(result["mae_diff"], (-18 + 6) / 4)
        self.assertLessEqual(result["ci95"][0], -6 + 1e-9)
        self.assertGreaterEqual(result["ci95"][1], 6 - 1e-9)

    def test_missing_input_read_only(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = run(date(2026, 12, 9), date(2026, 12, 9), root)
            self.assertEqual(result["period"], "PROSPECTIVE")
            self.assertEqual(result["coverage"][0]["status"], "MISSING_INPUT")
            self.assertEqual(list(root.iterdir()), [])
