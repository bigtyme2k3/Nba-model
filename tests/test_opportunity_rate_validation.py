import unittest
from datetime import date
from research.opportunity_rate_validation import (RateEvidence, get_rate, actual_count, build_rows,
                                                  summarize, aggregate, POLICY)
from tests.test_history_usage_replay import donor, pair
from tests.test_stat_opportunity_replay import rate
from tests.test_usage_prop_replay import TEAM, OPP, DATE


def window(n=10,v=10):
    return {"n":n,"minutes":n*24,"last_game_date":"2026-12-27",
            "per36":{"fga":v,"threes_att":v/2,"fta":3,"ast":4,"reb":6}}


def history(donors=None,profiles=None):
    if donors is None:
        donors=[donor(pairs=[pair(contrasts={"without_first_observed":{"metrics":{"fga":rate(8,14),"ast":rate(3,6)}}})])]
    if profiles is None:
        profiles=[{"player_id":"101","player":"A Player","team":TEAM,"windows":{"5":window(5,8),"10":window(),"20":window(20,11)}}]
    report={"date":DATE,"slate_teams":[TEAM,OPP],"donors":donors,
            "recent_opportunity_rates":{"schema":"prior_rate_windows_v1","windows":[5,10,20],
                                        "fields":["fga","threes_att","fta","ast","reb"],"players":profiles}}
    prior={"101":{"name":"A Player","team":TEAM,"minutes":20},
           "201":{"name":"Donor 201","team":TEAM,"minutes":20},
           "202":{"name":"Donor 202","team":TEAM,"minutes":20}}
    return RateEvidence(report,prior)


class RateTests(unittest.TestCase):
    def test_window_full_missing_and_future(self):
        day=date.fromisoformat(DATE)
        self.assertEqual(get_rate(window(),10,"fga",day),10)
        self.assertIsNone(get_rate(window(5),10,"fga",day))
        self.assertIsNone(get_rate(dict(window(),last_game_date=DATE),10,"fga",day))
        self.assertIsNone(get_rate(dict(window(),minutes=0),10,"fga",day))
        self.assertIsNone(get_rate(dict(window(),per36={"fga":None}),10,"fga",day))
        self.assertIsNone(get_rate(dict(window(),per36={"fga":1,"threes_att":2}),10,"fga",day))

    def test_historical_rate_residual_cap_and_fallback(self):
        e=history()
        p,status,support=e.forecasts(TEAM,"101","A Player","fga")
        self.assertEqual(p,{"R5":8,"R10":10,"R20":11,"R10H":11})
        self.assertEqual((status,support),("ACTIVE",1))
        p,status,support=e.forecasts(TEAM,"101","A Player","reb")
        self.assertEqual(p["R10H"],p["R10"])
        self.assertEqual(status,"INSUFFICIENT_FIRST_ABSENCE_SUPPORT")

    def test_unsupported_donor_weight_and_donor_conflict(self):
        e=history([donor(pairs=[pair(contrasts={"without_first_observed":{"metrics":{"ast":rate(3,5)}}})]),donor("202",pairs=[])])
        p,status,support=e.forecasts(TEAM,"101","A Player","ast")
        self.assertAlmostEqual(p["R10H"],4.25)
        p,status,support=history([donor(),donor()]).forecasts(TEAM,"101","A Player","ast")
        self.assertEqual(status,"DONOR_PROFILE_CONFLICT")
        self.assertEqual(p["R10H"],p["R10"])

    def test_duplicate_rate_profile_and_team_mismatch(self):
        p={"player_id":"101","player":"A Player","team":TEAM,"windows":{"10":window()}}
        self.assertEqual(history(profiles=[p,p]).forecasts(TEAM,"101","A Player","ast")[0],{})
        self.assertEqual(history().forecasts(OPP,"101","A Player","ast")[0],{})

    def test_actual_count_unknown_not_zero_and_physical_bounds(self):
        self.assertEqual(actual_count({"fg_att":"0","threes_att":"0"},"fga"),0)
        self.assertIsNone(actual_count({"fg_att":"","threes_att":"0"},"fga"))
        self.assertIsNone(actual_count({"fg_att":"2","threes_att":"3"},"fga"))
        self.assertIsNone(actual_count({"ast":"2.5"},"ast"))

    def test_oracle_and_projected_separate(self):
        from minutes_calibration import game_key
        g=OPP+" @ "+TEAM
        row={"date":DATE,"game":g,"player":"A Player","archive_player_id":"101",
             "archive_team":TEAM,"usage_replay_status":"MATCHED","stat":"AST","actual":3,
             "minutes":{"M0":18,"M1":30,"M2":21},"actual_minutes":18}
        b={"team_location":"Boston","team_name":"Celtics","player_id":"101","minutes":"18",
           "fg_att":"5","threes_att":"2","ft_att":"1","ast":"3","reb":"4"}
        rows,ex=build_rows([row],history(),{game_key(g,"A Player"):b})
        self.assertEqual(len(rows),5)
        self.assertEqual(ex,{})
        f=next(r for r in rows if r["field"]=="fga")
        self.assertEqual(f["oracle"]["R10"],5)
        self.assertAlmostEqual(f["projected"]["R10"],21*10/36)
        c=summarize(rows)["by_field"]["fga"]
        self.assertEqual(c["r10_oracle"]["mae"],0)
        self.assertAlmostEqual(c["r10_m2_minute_component_mae"],3*10/36)
        bad=dict(b,player_id="999")
        self.assertEqual(build_rows([row],history(),{game_key(g,"A Player"):bad})[0],[])

    def test_latest_rejected_blocks_earlier(self):
        g=OPP+" @ "+TEAM
        r={"policy":POLICY,"eligible":False,"frozen_weight":.25,"mode":"VALID","date":DATE,
           "archive_generated":"2026-12-28T18:00:00Z","game_keys":[g],"rows":[],
           "rate_evidence":{"status":"ARCHIVED_PAIR_EVIDENCE"}}
        new=dict(r,archive_generated="2026-12-28T19:00:00Z",mode="REJECTED_ARCHIVE_NO_GRADED_ROWS")
        self.assertEqual(aggregate([r,new])["excluded_games"],{"LATEST_ARCHIVE_REJECTED":1})


if __name__=="__main__":
    unittest.main()
