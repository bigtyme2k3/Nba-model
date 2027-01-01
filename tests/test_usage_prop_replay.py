import unittest
import pandas as pd

from research.minutes_prop_replay import capture, unique_profile_ids
from research.usage_prop_replay import (POLICY, extension, comparison, aggregate,
                                        reconcile_played_identity, paired_interval)

TEAM="Boston Celtics"
OPP="Miami Heat"
DATE="2026-12-28"


def calibrate(raw,market):
    return market+.03*(raw-market)


class FakeModel:
    def __init__(self):
        self.inputs=[]
    def predict(self, x):
        row=x.to_dict("records")[0]
        self.inputs.append(row)
        return [float(row["minutes"]*.5+row["usage"]*10+row["usage_pace"]*2)]


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.player={"player":"A Player","team":TEAM,"base_proj_min":20,"proj_min":36,
                     "projected_role":"BENCH"}
        self.row={"minutes":36.,"usage":.25,"avg_pace":100.,"usage_pace":.25*100/99,"roll5_pts":15.}
        self.profile={"team":TEAM,"usage":.2,"archive_player_id":"101"}
        self.adjustment={"team":TEAM,"base_usage":.2,"adjusted_usage":.25}
        self.quote={"book_key":"draftkings","side":"OVER","line":15.5,"price":-110,"market_probability":.5,"sigma":3.}
        self.model=FakeModel()
        pred=self.model.predict(pd.DataFrame([self.row]))[0]
        self.base=capture(self.player,"pts",self.row,tuple(self.row),self.model,pred,self.quote,calibrate)

    def extend(self, **kw):
        args={"result":self.base,"player":self.player,"row":self.row,
              "features":tuple(self.row),"model":self.model,"quote":self.quote,
              "calibrate":calibrate,"profile":self.profile,"adjustment":self.adjustment}
        args.update(kw)
        return extension(**args)

    def test_usage_only_factorial_independent_minutes(self):
        r=self.extend()
        self.assertEqual(r["usage_replay_status"],"MATCHED")
        self.assertTrue(r["usage_input_changed"])
        self.assertEqual([x["minutes"] for x in self.model.inputs[-2:]],[36,24])
        for x in self.model.inputs[-2:]:
            self.assertEqual(x["usage"],.2)
            self.assertAlmostEqual(x["usage_pace"],.2*100/99)
            self.assertEqual(x["avg_pace"],100.)
            self.assertEqual(x["roll5_pts"],15.)
        self.assertEqual(r["predictions"]["M1"],self.base["predictions"]["M1"])
        self.assertEqual(r["predictions"]["M2"],self.base["predictions"]["M2"])
        self.assertLess(r["predictions"]["U0"],r["predictions"]["M1"])
        self.assertLess(r["predictions"]["M2U0"],r["predictions"]["M2"])
        self.assertEqual(r["quote"],self.quote)
        self.assertEqual(self.row["usage"],.25)

    def test_no_change_no_spurious_prediction(self):
        n=len(self.model.inputs)
        r=self.extend(profile=dict(self.profile,usage=.25),adjustment=None)
        self.assertFalse(r["usage_input_changed"])
        self.assertEqual(r["predictions"]["M1"],r["predictions"]["U0"])
        self.assertEqual(r["predictions"]["M2"],r["predictions"]["M2U0"])
        self.assertEqual(len(self.model.inputs),n)

    def test_parity_and_identity_fail_closed(self):
        cases=[({"profile":dict(self.profile,archive_player_id=None)},"MISSING_OR_AMBIGUOUS_ARCHIVED_ID"),
               ({"profile":dict(self.profile,team=OPP)},"PROFILE_TEAM_MISMATCH"),
               ({"adjustment":dict(self.adjustment,team=OPP)},"ADJUSTMENT_TEAM_MISMATCH"),
               ({"adjustment":dict(self.adjustment,base_usage=.18)},"ADJUSTMENT_USAGE_PARITY_FAILED"),
               ({"row":dict(self.row,usage_pace=.9)},"USAGE_PACE_PARITY_FAILED"),
               ({"adjustment":None},"UNEXPLAINED_USAGE_CHANGE")]
        for kw,status in cases:
            r=self.extend(**kw)
            self.assertEqual(r["usage_replay_status"],status)
            self.assertNotIn("U0",r["predictions"])

    def test_profile_duplicates_not_arbitrarily_assigned(self):
        frame=pd.DataFrame([{"player":"A Player","player_id":"101.0"},
                            {"player":"A. Player","player_id":"102"},
                            {"player":"B Player","player_id":"101"},
                            {"player":"C Player","player_id":"103.0"}])
        self.assertEqual(unique_profile_ids(frame),{"C Player":"103"})

    def graded(self):
        r=self.extend()
        return {**r,"date":DATE,"game":f"{OPP} @ {TEAM}","actual":15,"actual_minutes":25,"win":0}

    def test_result_must_match_id_and_team(self):
        r=self.graded()
        boxes=[{"game_date":DATE,"game_id":"game","home_away":"home","team_location":"Boston","team_name":"Celtics",
                "player_id":"101","player_name":"A Player"},
               {"game_date":DATE,"game_id":"game","home_away":"away","team_location":"Miami","team_name":"Heat",
                "player_id":"202","player_name":"B Player"}]
        self.assertEqual(reconcile_played_identity([r],boxes,DATE)[0]["usage_replay_status"],"MATCHED")
        for change in ({"player_id":"102"},{"player_id":""}):
            bad=[dict(boxes[0],**change),boxes[1]]
            self.assertEqual(reconcile_played_identity([r],bad,DATE)[0]["usage_replay_status"],"RESULT_ID_OR_TEAM_MISMATCH")

    def test_comparison_reports_changed_cohort_and_insufficient_dates(self):
        r=self.graded()
        unchanged={**r,"player":"B Player","usage_input_changed":False,"archived_usage":.2}
        c=comparison([r,unchanged])
        self.assertEqual(c["all_matched"]["n"],2)
        self.assertEqual(c["changed_usage_only"]["player_games"],1)
        self.assertEqual(c["changed_usage_only"]["paired_usage_mae"]["PTS"]["original_minutes"]["status"],"INSUFFICIENT_DATES")
        self.assertAlmostEqual(c["changed_usage_only"]["mean_usage_delta_percentage_points"],5.)
        self.assertEqual(paired_interval([r,dict(r,date="2026-12-29")],"U0","M1")["status"],"OK")

    def test_latest_rejected_archive_blocks_older_game(self):
        r=self.graded()
        old={"policy":POLICY,"eligible":False,"frozen_weight":.25,"mode":"ARCHIVED_USAGE_ABLATION_NOT_LIVE_CAPTURE",
             "archive_commit":"a"*40,"date":DATE,"archive_generated":"2026-12-28T18:00:00Z","game_keys":[r["game"]],"rows":[r]}
        new=dict(old,archive_commit="b"*40,archive_generated="2026-12-28T19:00:00Z",rows=[],
                 mode="REJECTED_ARCHIVE_NO_GRADED_ROWS",rejection_reason="Hash mismatch")
        result=aggregate([old,new])
        self.assertEqual(result["usage_comparison"]["all_matched"]["n"],0)
        self.assertEqual(result["excluded_games"],{"LATEST_ARCHIVE_REJECTED":1})

if __name__=="__main__":
    unittest.main()
