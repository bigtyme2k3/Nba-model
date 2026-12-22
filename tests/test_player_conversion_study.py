import sys,unittest,math
from pathlib import Path
from datetime import date,timedelta
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"research"))
import player_conversion_study as s

class TestConversion(unittest.TestCase):
    def fixture(self):
        games=[]
        end=date(2026,12,20)
        for i in range(20):
            d=(end-timedelta(days=20-i)).isoformat()
            for j in range(3):
                a="opp" if j==0 else f"a{j}"
                h=f"h{j}"
                base={"day":d,"gid":f"{i}-{j}","poss":100.,"fouls":20.,"2pa":50.,"3pa":30.,"fta":20.,"2pm":25.,"3pm":12.,"ftm":15.}
                home=dict(base,team=h)
                away=dict(base,team=a)
                if j==0:
                    # Opponent's offense converts 20%; its actual allowed is home 60%.
                    away["2pm"]=10.;home["2pm"]=30.
                    home["fta"]=30.;home["ftm"]=22.
                games.append((home,away))
        return games

    def test_opponent_allowed_not_own(self):
        games=self.fixture();lg=s.league_prior(games,"2026-12-20");opp=s.opponent_prior(games,"2026-12-20","opp",lg)
        self.assertAlmostEqual(opp["allowed"]["2pa"],(300+200*lg["conv"]["2pa"])/700)
        self.assertAlmostEqual(opp["fta_per_attacking_poss"],(300+500*lg["fta_per_poss"])/1500)
        self.assertGreater(opp["allowed"]["2pa"],lg["conv"]["2pa"])

    def test_no_target_day_or_future(self):
        games=self.fixture();day="2026-12-20";lg=s.league_prior(games,day);opp=s.opponent_prior(games,day,"opp",lg)
        future=dict(games[-1][0],day=day,team="opp",**{"2pm":1000.});other=dict(games[-1][1],day=day)
        longer=games+[(future,other)]
        self.assertEqual(lg,s.league_prior(longer,day));self.assertEqual(opp,s.opponent_prior(longer,day,"opp",lg))

    def test_probability_adjustment(self):
        self.assertAlmostEqual(s.adjust(.4,.5,.5),.4)
        self.assertGreater(s.adjust(.4,.6,.5),.4)
        self.assertLess(s.adjust(.4,.4,.5),.4)
        self.assertEqual(s.adjust(0.,.6,.5),0.)
        self.assertEqual(s.adjust(1.,.6,.5),1.)

    def test_forecast_isolates_components(self):
        shot={"m2_minutes":30,"base_minutes":28,"attempt_rates":{"2pa":.2,"3pa":.1,"fta":.1},"recent_conversion":{"2pa":.5,"3pa":.3,"fta":.8},"season_conversion":{"2pa":.5,"3pa":.3,"fta":.8}}
        league={"conv":{"2pa":.5,"3pa":.4,"fta":.75},"fta_per_poss":.2}
        defense={"allowed":{"2pa":.6,"3pa":.4},"fta_per_attacking_poss":.25}
        counts={"2pa":(50,100),"3pa":(30,100),"fta":(80,100)}
        pred,probs,r,f=s.predict(shot,counts,league,defense)
        self.assertAlmostEqual(probs["c0"]["3pa"],40/125)
        self.assertEqual(probs["c1"]["fta"],probs["c0"]["fta"])
        self.assertEqual(r["2pa"],f["2pa"]);self.assertEqual(r["3pa"],f["3pa"])
        self.assertAlmostEqual(f["fta"],.1*math.sqrt(1.25))
        self.assertAlmostEqual(pred["f1"]-pred["s2"],30*(f["fta"]-.1)*.8)

    def test_zero_attempts_and_unknown(self):
        self.assertEqual(s.project({"2pa":0,"3pa":0,"fta":0},{"2pa":None,"3pa":None,"fta":None},30),0.)
        with self.assertRaises(ValueError):s.project({"2pa":.1,"3pa":0,"fta":0},{"2pa":None,"3pa":None,"fta":None},30)

    def test_proper_scores_and_unknown_filter(self):
        row={"date":"2026-12-01","actual_shots":{"2pa":10,"2pm":5,"3pa":2,"3pm":0,"fta":0,"ftm":0},"probs":{k:{"2pa":.5,"3pa":None if k=="recent" else .3,"fta":.8} for k in s.PROBS}}
        r=s.shot_scores([row],s.SHOT)
        self.assertEqual(r["attempts"],10);self.assertEqual(r["excluded_unknown_prior"],2)
        self.assertAlmostEqual(r["log_loss"]["c0"],math.log(2))
        self.assertAlmostEqual(r["brier"]["c0"],.25)
        self.assertEqual(s.shot_paired_log_loss([row,dict(row,date="2026-12-02")],s.SHOT,"c0","season")["ci95"],[0.,0.])

    def test_date_policy(self):
        r={"version":"SHOOT_REB_M2_FIXED_2026_12_21","policy":"READ_ONLY_RESEARCH_NO_LIVE_CHANGES","family":s.FAMILY,"epoch":s.EPOCH,"period":"discovery","start":"2026-12-09","end":"2026-12-21"}
        s.validate_report(r,"discovery")
        with self.assertRaises(ValueError):s.validate_report(dict(r,end="2026-12-22"),"discovery")
        with self.assertRaises(ValueError):s.validate_report(dict(r,period="prospective",start="2026-12-22",end="2026-12-22"),"prospective")
        s.validate_report(dict(r,period="prospective",start="2026-12-23",end="2026-12-23"),"prospective")

    def test_forecast_cutoff(self):
        r={"date":"2026-12-21","game":"A @ H","team":"h","player":"P","generated":"2026-12-21T22:00Z","execution":"2026-12-21T22:01Z","tip":"2026-12-22T00:00Z","prior_cutoff":"2026-12-21","m2_minutes":30,"actual_minutes":29,"actual_shots":{"pts":10},"actual":10}
        self.assertEqual(s.linked_opponent(r,r),"a")
        q=dict(r,execution=r["tip"]);self.assertIsNone(s.linked_opponent(q,q))

    def test_inconsistent_shots(self):
        r=dict(fg_made=5,fg_att=10,threes_made=2,threes_att=4,ft_made=1,ft_att=2,pts=13)
        self.assertEqual(s.shot_counts(r)["2pa"],6)
        self.assertIsNone(s.shot_counts(dict(r,pts=12)))

if __name__=="__main__":unittest.main()
