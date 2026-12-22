import sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"research"))
import absence_shot_rate_study as s

class TestU1(unittest.TestCase):
    def fixture(self):
        hist={"t":[]}
        for i in range(1,11):
            day=f"2026-12-{i:02}"
            played={"p":{"id":"p","label":"Recipient","name":"recipient","minutes":30,"2pa":6 if i<6 else 9,"3pa":3,"fta":2,"fga":9 if i<6 else 12}}
            if i<6:played["d"]={"id":"d","label":"Donor","name":"donor","minutes":35,"fga":15,"fta":5,"2pa":10,"3pa":5}
            hist["t"].append({"day":day,"gid":str(i),"players":played,"team":"t"})
        _,sp=s.prior_context(hist,"2026-12-11")
        return hist,sp

    def test_pair_rates(self):
        h,sp=self.fixture();r=s.pair_rates(h,sp,"t","p","d")
        self.assertEqual(r["games"],{"with":5,"without":5})
        self.assertAlmostEqual(r["with"]["2pa"],.2)
        self.assertAlmostEqual(r["without"]["2pa"],.3)
        self.assertAlmostEqual(r["all"]["2pa"],.25)

    def test_prior_no_outcome_leakage(self):
        h,sp=self.fixture();before=s.pair_rates(h,sp,"t","p","d")
        h["t"].append({"day":"2026-12-11","gid":"target","players":{"d":{"id":"d","name":"donor","label":"Donor","minutes":30,"fga":1000,"fta":1000}},"team":"t"})
        past,sp2=s.prior_context(h,"2026-12-11")
        self.assertEqual(s.pair_rates(past,sp2,"t","p","d"),before)
        self.assertEqual(s.donor_for(past,sp2,"t",["Donor"])[0]["id"],"d")

    def test_insufficient_pair_or_spells(self):
        h,sp=self.fixture();sp["d"]["since"]="2026-12-05"
        self.assertIsNone(s.pair_rates(h,sp,"t","p","d"))
        sp["d"]["team"]="other"
        self.assertEqual(s.donor_for(h,sp,"t",["Donor"])[1],"unresolved_or_ambiguous_out")

    def test_donor_threshold(self):
        h,sp=self.fixture();r,e=s.donor_for(h,sp,"t",["Donor"])
        self.assertIsNone(e);self.assertAlmostEqual(r["expected_shot_equiv"],8.6)
        self.assertEqual(s.donor_for(h,sp,"t",[])[1],"no_listed_out")
        self.assertEqual(s.donor_for(h,sp,"t",["Unknown"])[1],"unresolved_or_ambiguous_out")
        self.assertEqual(s.donor_for(h,sp,"t",["Donor","Donor"])[1],"invalid_out_list")

    def test_same_minutes_and_control(self):
        h,sp=self.fixture();pair=s.pair_rates(h,sp,"t","p","d")
        shot={"attempt_rates":{"2pa":.2,"3pa":.1,"fta":.1},"season_conversion":{"2pa":.5,"3pa":.3,"fta":.8},"m2_minutes":30}
        p={"m2_season_conversion":s.points(shot["attempt_rates"],shot["season_conversion"],30),"v1":15,"m2_v1_rate":15,"base_season_conversion":15}
        preds,rates=s.predict(shot,p,pair)
        self.assertAlmostEqual(rates["u0"]["2pa"],.225)
        self.assertAlmostEqual(rates["u1"]["2pa"],.25)
        self.assertAlmostEqual(preds["u1"]-preds["s2"],1.5-.4)
        self.assertIsNone(s.points({"2pa":.3,"3pa":0,"fta":0},{"2pa":None,"3pa":None,"fta":None},30))

    def test_ledger_exact_match(self):
        r={"date":"2026-12-21","game":"A @ H","phase":"ADJUSTED","away":"A","home":"H","prediction_generated_at":"2026-12-21T22:00:00Z","recorded_at_utc":"2026-12-21T22:00:02Z","tip":"2026-12-22T00:00:00Z","injury_feed_healthy":True,"home_out":["Donor"],"away_out":[]}
        q={"date":r["date"],"game":r["game"],"team":"h","generated":r["prediction_generated_at"],"execution":r["prediction_generated_at"],"tip":r["tip"],"prior_cutoff":r["date"]}
        self.assertEqual(s.ledger_link(q,s.ledger_idx([r])),(["Donor"],None))
        self.assertEqual(s.ledger_link(q,s.ledger_idx([r,r]))[1],"missing_or_ambiguous_adjusted_ledger")
        self.assertEqual(s.ledger_link(dict(q,execution="2026-12-21T22:01:00Z"),s.ledger_idx([r]))[1],"not_synchronized_pretip_ledger")
        self.assertEqual(s.ledger_link(q,s.ledger_idx([dict(r,recorded_at_utc=r["tip"])]))[1],"not_synchronized_pretip_ledger")

    def test_paired_ci(self):
        rows=[{"date":"2026-12-01","actual":10,"u1":11,"v1":13},{"date":"2026-12-02","actual":10,"u1":11,"v1":13}]
        self.assertEqual(s.ci(rows,"v1")["ci95"],[-2.,-2.])
        self.assertIsNone(s.ci(rows[:1],"v1")["ci95"])

    def test_report_boundaries(self):
        r={"family":s.FAMILY,"epoch":s.EPOCH,"version":"SHOOT_REB_M2_FIXED_2026_12_21","policy":"READ_ONLY_RESEARCH_NO_LIVE_CHANGES","period":"discovery","start":"2026-12-09","end":"2026-12-21"}
        s.validate_report(r,"discovery")
        with self.assertRaises(ValueError):s.validate_report(dict(r,end="2026-12-22"),"discovery")
        with self.assertRaises(ValueError):s.validate_report(dict(r,period="prospective",start="2026-12-22",end="2026-12-22"),"prospective")
        with self.assertRaises(ValueError):s.validate_report(dict(r,period="prospective",start="2026-12-23",end="2026-12-23"),"discovery")
        s.validate_report(dict(r,period="prospective",start="2026-12-23",end="2026-12-23"),"prospective")

    def test_invalid_shot_counts(self):
        r=dict(fg_made=5,fg_att=10,threes_made=2,threes_att=4,ft_made=1,ft_att=2,pts=13)
        self.assertEqual(s.shot_counts(r)["2pa"],6)
        self.assertIsNone(s.shot_counts(dict(r,pts=12)))

if __name__=="__main__":unittest.main()
