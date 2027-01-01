import unittest
from datetime import date, timedelta

import numpy as np

from research import direct_team_scoring_study as s
from teams import TEAM_NAMES

H, A = TEAM_NAMES[:2]
DAY = "2026-12-22"

def game_row(day="2026-12-22",gid="1",home=H,away=A,hs=115,aws=105):
    return {"game_date":day,"game_id":gid,"home_team":home,"away_team":away,
            "is_final":"True","in_progress":"False","home_score":hs,"away_score":aws,
            "actual_total":hs+aws,"actual_spread":hs-aws}

def archived(day=DAY,phase="ADJUSTED"):
    d=date.fromisoformat(day)
    return {"date":day,"phase":phase,"home":H,"away":A,
            "prediction_generated_at":day+"T16:00:00Z","recorded_at_utc":day+"T16:01:00Z",
            "tip":(d+timedelta(days=1)).isoformat()+"T01:00:00Z",
            "pred_total":220,"pred_home_margin":4,"market_total":218,"market_home_line":-2}

def history(cutoff=DAY):
    # Synthetic prior schedule: 10 rounds with all 30 teams, rotated opponents.
    d=date.fromisoformat(cutoff)
    rows={}
    for i in range(1,11):
        day=(d-timedelta(days=i)).isoformat()
        order=list(TEAM_NAMES)
        order=order[i:]+order[:i]
        for j in range(0,30,2):
            h,a=order[j:j+2]
            g=s.Game(day,f"{i}-{j}",h,a,115.+s.TEAMS[h]/5,105.+s.TEAMS[a]/5)
            rows[g.key]=g
    return rows

class T1Tests(unittest.TestCase):
    def test_score_and_spread_sign(self):
        self.assertEqual(s.score_pair(220,4),(112,108))
        self.assertEqual(s.score_pair(220,-4),(108,112))
        for t,m in [(None,4),(220,None),(220,220),(float('nan'),0),(0,0)]:
            self.assertIsNone(s.score_pair(t,m))

    def test_final_scores_reject_duplicates_and_invalid_results(self):
        good=game_row()
        invalid=[{**good,"is_final":"False"},{**good,"actual_total":999},{**good,"in_progress":"True"}]
        for r in invalid:
            self.assertEqual(s.final_games([r])[0],{})
        self.assertEqual(len(s.final_games([good])[0]),1)
        self.assertEqual(s.final_games([good,good])[0],{})
        # A corrupted duplicate cannot make an otherwise valid record ambiguous-but-eligible.
        self.assertEqual(s.final_games([good,{**good,"actual_total":999}])[0],{})
        another=game_row(gid="2",away=TEAM_NAMES[3])
        self.assertEqual(s.final_games([good,another])[0],{})

    def test_cutoff_is_strict_and_earlier_of_generation_and_slate(self):
        r=archived()
        self.assertEqual(s.cutoff_for(r),DAY)
        prev="2026-12-21"
        self.assertEqual(s.cutoff_for({**r,"prediction_generated_at":prev+"T17:00:00Z"}),prev)
        for bad in [{"recorded_at_utc":r["tip"]},{"prediction_generated_at":None},
                    {"tip":"2026-12-23T01:00:00"},{"recorded_at_utc":DAY+"T15:00:00Z"},
                    {"tip":"2026-12-23T19:00:00Z"}]:
            self.assertIsNone(s.cutoff_for({**r,**bad}))

    def test_direct_scoring_has_no_same_day_or_future_leakage(self):
        dates=history()
        first=s.direct_predictions(s.fit_prior(dates,DAY),H,A)
        self.assertIsNotNone(first)
        modified=dict(dates)
        for day in (DAY,"2026-12-23"):
            g=s.Game(day,day,H,A,300.,20.)
            modified[g.key]=g
        self.assertEqual(first,s.direct_predictions(s.fit_prior(modified,DAY),H,A))
        old=s.Game("2026-11-10","old",H,A,300.,20.)
        modified[old.key]=old
        self.assertEqual(first,s.direct_predictions(s.fit_prior(modified,DAY),H,A))

    def test_venue_and_defense_effects_are_independent(self):
        x=s.design(True,H,A)
        y=s.design(False,A,H)
        self.assertEqual((x[0],x[1],y[0],y[1]),(1,.5,1,-.5))
        self.assertEqual(np.count_nonzero(x),4)
        self.assertEqual(x[2+s.TEAMS[H]],1)
        self.assertEqual(x[2+len(s.TEAMS)+s.TEAMS[A]],1)

    def test_insufficient_prior_window_returns_missing(self):
        self.assertIsNone(s.fit_prior({},DAY))
        g=history()
        g={k:v for k,v in g.items() if v.home!=H and v.away!=H}
        self.assertIsNone(s.direct_predictions(s.fit_prior(g,DAY),H,A))

    def test_market_changes_do_not_change_candidate(self):
        g=history()
        r=archived()
        first,reason=s.predict(r,H,A,g,{})
        self.assertIsNone(reason)
        second,_=s.predict({**r,"market_total":250,"market_home_line":20},H,A,g,{})
        self.assertEqual(first["forecasts"],second["forecasts"])
        self.assertNotEqual(first["market_implied"],second["market_implied"])
        f=first["forecasts"]
        for i in (0,1):
            self.assertEqual(f["t1_blend"][i],(f["v1"][i]+f["t1"][i])/2)

    def test_forecast_only_never_grades_target(self):
        g=history()
        r=archived()
        a=s.evaluate(g,[r],DAY,DAY,"discovery",forecast_only=True)
        target=s.Game(DAY,"target",H,A,200.,50.)
        g[target.key]=target
        b=s.evaluate(g,[r],DAY,DAY,"discovery",forecast_only=True)
        self.assertEqual(a,b)
        self.assertNotIn("actual",a["rows"][0])
        self.assertNotIn("phases",a)

    def test_phases_and_coverage_are_separate_and_duplicates_fail_closed(self):
        g=history()
        target=s.Game(DAY,"target",H,A,120.,100.)
        g[target.key]=target
        early,adj=archived(phase="EARLY"),archived()
        result=s.evaluate(g,[early,adj,adj],DAY,DAY,"discovery")
        self.assertEqual(result["phases"]["EARLY"]["games"],1)
        self.assertEqual(result["phases"]["ADJUSTED"]["archive_with_valid_finals"],1)
        self.assertEqual(result["phases"]["ADJUSTED"]["matched_coverage"],0)
        self.assertEqual(result["exclusions"]["ADJUSTED"]["duplicate_phase_key"],1)

    def test_gate_and_prospective_date_boundary(self):
        for start,end,period in [(DAY,DAY,"prospective"),("2026-12-23","2026-12-23","discovery")]:
            with self.assertRaises(ValueError):
                s.evaluate({},[],start,end,period)
        report=s.evaluate({},[],"2026-12-24","2026-12-24","prospective")
        self.assertEqual(report["phases"]["ADJUSTED"]["review"]["status"],"HOLD")
        self.assertFalse(report["phases"]["ADJUSTED"]["review"]["prospective_review_eligible"])

    def test_date_block_bootstrap_is_reproducible(self):
        rows=[]
        for i in range(2):
            rows.append({"date":f"2026-12-2{i}","actual":(100,100),
                         "forecasts":{"t1_blend":(101,100),"v1":(103,101)}})
        self.assertEqual(s.paired_ci(rows,"t1_blend","v1"),[-1.5,-1.5])
        self.assertIsNone(s.paired_ci(rows[:1],"t1_blend","v1"))

if __name__=="__main__":
    unittest.main()
