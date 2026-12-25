import importlib.util
from pathlib import Path
import unittest
import math

path=Path(__file__).resolve().parents[1]/"research"/"wowy_v1_study.py"
spec=importlib.util.spec_from_file_location("wowy_v1_study",path)
w=importlib.util.module_from_spec(spec);spec.loader.exec_module(w)

def player(pid,name,m=30,pts=12):
    return {"id":pid,"name":name,"label":name,"minutes":m,"PTS":pts,"AST":4,"REB":5,"THREES":2,"fga":10,"fta":2}
def box(t,d,opp,donor=True,pts=100):
    p={"recipient":player("recipient","recipient")}
    if donor:p["donor"]=player("donor","donor",pts=20)
    return {"team":t,"day":d,"gid":d+t,"opp":opp,"poss":100,"defposs":100,"counts":{k:pts for k in w.STATS},"allowed":{k:pts for k in w.STATS},"players":p}

class TestWowy(unittest.TestCase):
    def test_shrink(self):
        self.assertEqual(w.shrink(1,3,200,200),(2,0.5))
        self.assertAlmostEqual(w.shrink(100,110,550,550)[0],105)
        self.assertAlmostEqual(w.shrink(100,110,550,850)[0],103.92857142857143)
        self.assertLess(w.shrink(1,3,60,200)[1],w.shrink(1,3,600,200)[1])
        with self.assertRaises(ValueError):w.shrink(1,2,0,200)
    def test_embargo_and_replay(self):
        self.assertEqual(w.calendar("2026-12-24","2026-12-24","prospective"),["2026-12-24"])
        for start,end,period in (("2026-12-23","2026-12-23","prospective"),("2026-12-22","2026-12-23","discovery"),("2026-12-12","2026-12-11","discovery")):
            with self.assertRaises(ValueError):w.calendar(start,end,period)
    def test_prior_only_factor(self):
        idx={}
        for t in ("a","b","c","d","e","f"):
            idx[t]=[box(t,f"2026-11-{d:02}","z") for d in range(1,22)]
        s=w.Study(idx)
        self.assertEqual(s.factor("a","2026-11-21","PTS","def"),1)
        idx["a"][-1]["allowed"]["PTS"]=9999 # same date must never be visible
        self.assertEqual(w.Study(idx).factor("a","2026-11-21","PTS","def"),1)
        self.assertIsNone(s.factor("a","2026-11-03","PTS","def"))
        self.assertGreater(w.Study(idx).factor("a","2026-11-22","PTS","def"),1)
    def test_team_spell_and_principal(self):
        history={"a":[box("a",f"2026-11-{d:02}","b",donor=d not in (10,11,12)) for d in range(1,16)]}
        hist,spell=w.prior_context(history,"2026-11-15")
        self.assertEqual(len(hist["a"]),14)
        d,err=w.donor_for(hist,spell,"a",["donor"])
        self.assertIsNone(err);self.assertEqual(d["id"],"donor")
        self.assertAlmostEqual(d["expected_shot_equiv"],7*10.88/10)
        self.assertEqual(w.donor_for(hist,spell,"a",["donor","unknown"])[1],"unresolved_or_ambiguous_out")
    def test_control_and_m2_fixed(self):
        base={"date":"2026-12-22","market":"PROP","stat":"PTS","game":"Away @ Home","player":"P","projection":20,"model_family_id":w.FAMILY,"evidence_epoch":w.EPOCH,"model_artifact_id":"a","execution_generated_at_utc":"2026-12-22T20:00:00Z","prediction_generated_at_utc":"2026-12-22T20:00:00Z","commence_time":"2026-12-23T00:00:00Z","base_projected_minutes":30,"projected_minutes":38}
        s,_,_=w.latest_snapshots([base],"2026-12-22")
        self.assertEqual(next(iter(s.values()))["m2"],32)
        s,_,_=w.latest_snapshots([base,{**base,"projection":21}],"2026-12-22")
        self.assertFalse(s)
        s,_,_=w.latest_snapshots([base,{**base,"model_family_id":"other","execution_generated_at_utc":"2026-12-22T20:01:00Z"}],"2026-12-22")
        self.assertFalse(s)
    def test_gate_no_discovery_promotion(self):
        rows=[{"date":"2026-12-22","actual":10,"v1":20,"w1":10,"weight":.5}]
        s=w.summary(rows,("v1","w1"),"discovery",1,1)
        self.assertEqual(s["decision"],"HOLD")
        self.assertIsNone(s["paired"]["v1"]["ci95"])
    def test_ledger_requires_explicit_healthy_out(self):
        r={"date":"2026-12-22","game":"Away @ Home","home":"Home","away":"Away","prediction_generated_at":"2026-12-22T20:00:00Z","recorded_at_utc":"2026-12-22T20:01:00Z","tip":"2026-12-23T00:00:00Z","injury_feed_healthy":True,"home_out":["A"],"away_out":[]}
        self.assertIsNotNone(w.healthy_ledger(r))
        for changed in ({"injury_feed_healthy":False},{"away_out":None},{"home_out":["A","a"]},{"recorded_at_utc":"2026-12-23T00:00:00Z"}):
            self.assertIsNone(w.healthy_ledger({**r,**changed}))
if __name__=="__main__":unittest.main()
