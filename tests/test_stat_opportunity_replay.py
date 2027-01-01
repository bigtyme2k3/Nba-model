import unittest
from tests import test_usage_prop_replay as fixture
from tests.test_history_usage_replay import donor, pair, metric
from tests.test_usage_prop_replay import TEAM, OPP, DATE, calibrate
from research.stat_opportunity_replay import (StatEvidence, rate_residual, valid_rate,
                                              capture_opportunity, aggregate, POLICY)


def rate(w=10,n=14,a=10,b=5):
    return dict(metric(w,n,a,b),with_per36=w,without_per36=n,per36_difference=n-w)


def profile(d="201", fields=None, **kw):
    if fields is None:
        fields={"pts":rate(10,20),"reb":rate(4,8),"ast":rate(3,6),
                "threes":rate(1,3),"fga":rate(8,12),"threes_att":rate(3,6),"pra":rate(17,34)}
    return pair(d,contrasts={"without_first_observed":{"metrics":fields}},**kw)


def evidence(ds=None,prior=None):
    ds=[donor(pairs=[profile()])] if ds is None else ds
    prior={d:{"name":"Donor "+d,"team":TEAM,"minutes":20} for d in ("201","202")} if prior is None else prior
    return StatEvidence({"slate_teams":[TEAM,OPP],"donors":ds},prior)


class StatRules(unittest.TestCase):
    def test_rate_validity(self):
        self.assertEqual(valid_rate(rate()),(10,14,4,5))
        for r in (None,rate(b=2),rate(-1,4),dict(rate(),per36_difference=999),dict(rate(),without_per36=float("nan"))):
            self.assertIsNone(valid_rate(r))

    def test_residual_not_double_counted(self):
        self.assertEqual(rate_residual(rate(),12),("SUPPORTED",1))
        self.assertEqual(rate_residual(rate(),15),("BASELINE_ALREADY_REFLECTS_ABSENCE",0))
        self.assertEqual(rate_residual(rate(14,10),12),("SUPPORTED",-1))
        self.assertEqual(rate_residual(rate(14,10),9),("BASELINE_ALREADY_REFLECTS_ABSENCE",0))

    def test_attempt_gate(self):
        self.assertEqual(rate_residual(rate(),12,rate(9,8),True),("ATTEMPT_DIRECTION_DISAGREEMENT",0))
        self.assertEqual(rate_residual(rate(),12,None,True),("INSUFFICIENT_ATTEMPT_SUPPORT",0))
        self.assertEqual(rate_residual(rate(),12,rate(8,9,b=3),True),("SUPPORTED",.75))
        self.assertEqual(rate_residual(rate(),12,None,False),("SUPPORTED",1))

    def test_per_stat_support_independent(self):
        e=evidence([donor(pairs=[profile(fields={"ast":rate(3,6),"pts":rate(10,20)})])])
        self.assertEqual(e.adjustment(TEAM,"101","A Player","AST",3,24)["opportunity_status"],"ACTIVE")
        self.assertEqual(e.adjustment(TEAM,"101","A Player","PTS",10,24)["opportunity_status"],"INSUFFICIENT_STAT_OPPORTUNITY_SUPPORT")
        self.assertEqual(e.adjustment(TEAM,"101","A Player","THREES",1,24)["opportunity_delta"],0)

    def test_game_minutes_conversion_and_cap(self):
        e=evidence()
        r=e.adjustment(TEAM,"101","A Player","REB",4,24)
        # B=6, residual (8-6)*.5=1 per36, game delta .667, capped .4.
        self.assertAlmostEqual(r["opportunity_delta"],.4)
        r=e.adjustment(TEAM,"101","A Player","REB",5,24)
        self.assertAlmostEqual(r["opportunity_delta"],1/6)

    def test_negative_delta_cap(self):
        e=evidence([donor(pairs=[profile(fields={"ast":rate(10,4)})])])
        self.assertAlmostEqual(e.adjustment(TEAM,"101","A Player","AST",6,24)["opportunity_delta"],-.6)

    def test_unsupported_donor_denominator(self):
        e=evidence([donor(pairs=[profile()]),donor("202",pairs=[])])
        r=e.adjustment(TEAM,"101","A Player","REB",4,24)
        self.assertAlmostEqual(r["opportunity_delta"],1/3)
        self.assertEqual(r["supported_donors"],1)
        self.assertEqual(r["eligible_donors"],2)

    def test_conflicting_donor_recipient_fail_closed(self):
        for e,status in [(evidence([donor(),donor()]),"DONOR_PROFILE_CONFLICT"),
                         (evidence([donor(pairs=[profile(),profile()])]),"AMBIGUOUS_RECIPIENT_PAIR"),
                         (evidence([donor(pairs=[profile(recipient="Wrong")])]),"PAIR_IDENTITY_CONFLICT"),
                         (evidence([donor(pairs=[profile(recipient_report_status="QUESTIONABLE")])]),"RECIPIENT_REPORT_UNCERTAIN_OR_OUT")]:
            r=e.adjustment(TEAM,"101","A Player","PTS",10,24)
            self.assertEqual(r["opportunity_status"],status)
            self.assertEqual(r["opportunity_delta"],0)
            self.assertEqual(r["supported_donors"],0)

    def test_no_out_no_baseline(self):
        self.assertEqual(evidence([]).adjustment(TEAM,"101","A Player","PTS",10,24)["opportunity_status"],"NO_NEW_OUT_PROXY")
        self.assertEqual(evidence().adjustment(TEAM,"101","A Player","PTS",0,24)["opportunity_status"],"INVALID_BASELINE")
        self.assertEqual(evidence().adjustment(TEAM,"201","Donor 201","PTS",10,24)["opportunity_status"],"RECIPIENT_IS_OUT_DONOR")

    def test_latest_rejected_archive_blocks_older(self):
        g=OPP+" @ "+TEAM
        old={"policy":POLICY,"eligible":False,"frozen_weight":.25,"mode":"VALID",
             "archive_generated":"2026-12-28T18:00:00Z","date":DATE,
             "game_keys":[g],"rows":[],"opportunity_evidence":{"status":"ARCHIVED_PAIR_EVIDENCE"}}
        new=dict(old,archive_generated="2026-12-28T19:00:00Z",mode="REJECTED_ARCHIVE_NO_GRADED_ROWS")
        r=aggregate([old,new])
        self.assertEqual(r["excluded_games"],{"LATEST_ARCHIVE_REJECTED":1})
        self.assertEqual(r["opportunity_comparison"]["all_matched"]["n"],0)


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.UsageTests()
        self.f.setUp()

    def hook(self,e):
        f=self.f
        return capture_opportunity(e)(f.base,f.player,f.row,tuple(f.row),f.model,f.quote,calibrate,f.profile,f.adjustment)

    def test_model_inputs_unchanged_and_reference_exact(self):
        f=self.f
        # Fake model outputs 14.4 at 24 min (~21.6/36). Make absence rate higher.
        e=evidence([donor(pairs=[profile(fields={"pts":rate(20,30),"fga":rate(10,15)})])])
        r=self.hook(e)
        self.assertEqual(r["opportunity_status"],"ACTIVE")
        self.assertGreater(r["predictions"]["M2O"],r["predictions"]["M2U0"])
        self.assertEqual(f.model.inputs[-1],f.model.inputs[-2])
        self.assertEqual(f.model.inputs[-1]["minutes"],r["minutes"]["M2"])
        self.assertEqual(f.model.inputs[-1]["usage"],.2)
        self.assertEqual(f.model.inputs[-1]["roll5_pts"],15)
        self.assertEqual(f.row["usage"],.25)
        self.assertEqual(r["quote"],f.quote)

    def test_last_baseline_reconstruction_mismatch_fails_closed(self):
        f=self.f
        original=f.model.predict
        calls=0
        def predict(x):
            nonlocal calls
            calls+=1
            result=original(x)
            return [result[0]+1] if calls==3 else result
        f.model.predict=predict
        r=self.hook(evidence())
        self.assertEqual(r["opportunity_status"],"COUNTERFACTUAL_FAILED")
        self.assertEqual(r["predictions"]["M2O"],r["predictions"]["M2U0"])
        self.assertEqual(r["probabilities"]["M2O"],r["probabilities"]["M2U0"])

    def test_fallback_exact(self):
        for e in (None,evidence([])):
            r=self.hook(e)
            self.assertEqual(r["predictions"]["M2O"],r["predictions"]["M2U0"])
            self.assertEqual(r["probabilities"]["M2O"],r["probabilities"]["M2U0"])


if __name__=="__main__":
    unittest.main()
