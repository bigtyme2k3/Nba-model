import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"research"))
import points_error_bridge as b

class BridgeTests(unittest.TestCase):
    def test_exact_reconciliation(self):
        s={"actual_minutes":20,"m2_minutes":10,"actual_shots":{"2pa":10,"2pm":5,"3pa":0,"3pm":0,"fta":0,"ftm":0},"attempt_rates":{"2pa":.3,"3pa":0,"fta":0},"season_conversion":{"2pa":.4,"3pa":None,"fta":None}}
        p={"m2_season_conversion":2.4,"v1":3,"actual":10}
        c=b.bridge(s,p)
        self.assertAlmostEqual(sum(c.values()),7)
        self.assertAlmostEqual(c["s2_minus_v1"],-.6)
        self.assertGreater(c["minutes"],0)
        self.assertGreater(c["attempt_rate"],0)
        self.assertGreater(c["conversion"],0)
    def test_unseen_shot_type(self):
        s={"actual_minutes":20,"m2_minutes":10,"actual_shots":{"2pa":10,"2pm":5,"3pa":1,"3pm":1,"fta":0,"ftm":0},"attempt_rates":{"2pa":.3,"3pa":0,"fta":0},"season_conversion":{"2pa":.4,"3pa":None,"fta":None}}
        self.assertIsNone(b.bridge(s,{"m2_season_conversion":2.4,"v1":3,"actual":13}))
    def test_no_actual_attempts(self):
        s={"actual_minutes":20,"m2_minutes":10,"actual_shots":{"2pa":0,"2pm":0,"3pa":0,"3pm":0,"fta":0,"ftm":0},"attempt_rates":{"2pa":.3,"3pa":0,"fta":0},"season_conversion":{"2pa":.4,"3pa":None,"fta":None}}
        c=b.bridge(s,{"m2_season_conversion":2.4,"v1":3,"actual":0})
        self.assertAlmostEqual(sum(c.values()),-3)
        self.assertEqual(c["conversion"],0)

if __name__=="__main__":unittest.main()
