import sys
import unittest
from datetime import date,timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"research"))
import pace_study as s

class TestPaceStudy(unittest.TestCase):
    def test_cutoff_prior_day(self):
        d=date(2026,12,21)
        r={"tip":"2026-12-22T00:00:00Z","recorded_at_utc":"2026-12-21T19:00:00Z","prediction_generated_at":"2026-12-21T18:00:00Z"}
        self.assertEqual(s.cutoff_for(r,d),d)
        r["prediction_generated_at"]="2026-12-21T02:00:00Z"
        self.assertEqual(s.cutoff_for(r,d),d-timedelta(days=1))
        r["recorded_at_utc"]=r["tip"]
        self.assertIsNone(s.cutoff_for(r,d))

    def fixtures(self):
        d=date(2026,12,20);games=[]
        for i in range(25):
            for j,(a,h) in enumerate((("a","b"),("c","d"),("a","c"))):
                p=100+(j-1)*4
                games.append(dict(date=d-timedelta(days=25-i),gid=f"{i}-{j}",away=a,home=h,ap=p,hp=p,pace=p,as_=110,hs=112))
                games[-1]["as"]=games[-1].pop("as_")
        return d,games

    def test_prior_only(self):
        d,games=self.fixtures()
        f=s.forecasts(games,d,"a","b",s.schedule_fit(games,d))
        future=dict(games[-1],date=d,pace=10000,ap=10000,hp=10000,hs=10000)
        g=games+[future,dict(future,date=d+timedelta(days=1))]
        self.assertEqual(f,s.forecasts(g,d,"a","b",s.schedule_fit(g,d)))
        self.assertIn("midpoint20",f)
        self.assertIsNone(s.forecasts(g,d,"a","z",s.schedule_fit(g,d)))

    def test_window_strict(self):
        r=[(100.,110.,112.,100.)]*19
        self.assertIsNone(s.midpoint(r,r,20))
        self.assertEqual(s.midpoint(r,r,10),100.)

    def test_bad_score_identity(self):
        r={"points":100,"field_goals_attempted":85,"offensive_rebounds":10,"turnovers":12,"free_throws_attempted":20,"field_goals_made":35,"three_point_field_goals_made":10,"free_throws_made":20,"three_point_field_goals_attempted":30}
        self.assertAlmostEqual(s.parse_side(r)[1],95.8)
        self.assertIsNone(s.parse_side(dict(r,points=99)))
        self.assertIsNone(s.parse_side(dict(r,three_point_field_goals_attempted=90)))

    def test_duplicate_box_pair(self):
        r={"game_date":"2026-12-20","game_id":"g","points":100,"field_goals_attempted":85,"offensive_rebounds":10,"turnovers":12,"free_throws_attempted":20,"field_goals_made":35,"three_point_field_goals_made":10,"free_throws_made":20,"three_point_field_goals_attempted":30}
        a=dict(r,home_away="away",team_name="A",team_location="A")
        h=dict(r,home_away="home",team_name="B",team_location="B")
        self.assertEqual(len(s.index_boxes([a,h])[0]),1)
        self.assertEqual(s.index_boxes([a,h,dict(a,game_id="h"),dict(h,game_id="h")])[0],[])
        self.assertEqual(s.index_boxes([a,h,a])[0],[])

    def test_bootstrap_deterministic(self):
        r=[{"date":"2026-12-01","c":2,"b":3,"a":1},{"date":"2026-12-02","c":2,"b":3,"a":1}]
        self.assertEqual(s.paired(r,"c","b","a")["ci95"],[-1.,-1.])
        self.assertIsNone(s.paired(r[:1],"c","b","a")["ci95"])

    def test_prospective_cutoff(self):
        with self.assertRaises(ValueError):s.run(Path("."),date(2026,12,21),date(2026,12,21),"prospective")

if __name__=="__main__":unittest.main()
