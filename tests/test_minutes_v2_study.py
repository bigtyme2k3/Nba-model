import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from minutes_v2_study import eligible, metrics, projection, run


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

    def test_missing_input_read_only(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = run(date(2026, 12, 9), date(2026, 12, 9), root)
            self.assertEqual(result["period"], "PROSPECTIVE")
            self.assertEqual(result["coverage"][0]["status"], "MISSING_INPUT")
            self.assertEqual(list(root.iterdir()), [])
