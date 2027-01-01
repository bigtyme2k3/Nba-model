import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from research.history_usage_replay import (POLICY, Evidence, aggregate, capture_history,
                                            choose_snapshot, residual_lift, supported_metric,
                                            validate_report)
from tests import test_usage_prop_replay as fixture
from tests.test_usage_prop_replay import TEAM, OPP, DATE, calibrate


def metric(w=.1,n=.3,a=10,b=5):
    return {"status":"SUPPORTED","with_mean":w,"without_mean":n,"difference":n-w,
            "with_n":a,"without_n":b}


def pair(d="201", **kw):
    return {"team":TEAM,"donor_id":d,"recipient_id":"101","recipient":"A Player",
            "recipient_report_status":"UNLISTED_UNKNOWN",
            "contrasts":{"without_first_observed":{"metrics":{"usage_share":metric()}}},
            **kw}


def donor(d="201", pairs=None, **kw):
    return {"status":"NEW_OUT_PROXY","team":TEAM,"donor_id":d,"donor":"Donor "+d,
            "pairs":[pair(d)] if pairs is None else pairs,**kw}


def evidence(ds=None, prior=None):
    ds=[donor()] if ds is None else ds
    prior={d:{"name":"Donor "+d,"team":TEAM,"minutes":20} for d in ("201","202")} if prior is None else prior
    return Evidence({"slate_teams":[TEAM,OPP],"donors":ds},prior)


class HistoryRules(unittest.TestCase):
    def test_residual_shrinks_and_never_recounts_full_effect(self):
        self.assertAlmostEqual(residual_lift(metric(),.25),.025)
        self.assertEqual(residual_lift(metric(),.31),0)
        self.assertAlmostEqual(residual_lift(metric(.3,.1),.15),-.025)
        self.assertEqual(residual_lift(metric(.3,.1),.09),0)
        self.assertIsNone(residual_lift(metric(b=2),.2))
        self.assertFalse(supported_metric(dict(metric(),difference=.5),usage=True))
        self.assertFalse(supported_metric(dict(metric(),with_mean=float("nan")),usage=True))
        self.assertFalse(supported_metric(metric(0,1.1),usage=True))
        self.assertFalse(supported_metric(None,usage=True))
        self.assertAlmostEqual(residual_lift(dict(metric(),with_mean=".1",without_mean=".3"),.25),.025)

    def test_cap_and_baseline_fallback(self):
        e=evidence()
        r=e.adjustment(TEAM,"101","A Player",.2)
        self.assertEqual(r["history_status"],"ACTIVE")
        self.assertAlmostEqual(r["history_delta"],.0325)
        self.assertEqual(e.adjustment(TEAM,"101","A Player",.31)["history_status"],"BASELINE_ALREADY_REFLECTS_ABSENCE")
        self.assertEqual(e.adjustment(OPP,"101","A Player",.2)["history_usage"],.2)
        self.assertEqual(e.adjustment(TEAM,"201","Donor 201",.2)["history_status"],"RECIPIENT_IS_OUT_DONOR")

    def test_unsupported_donor_stays_in_denominator(self):
        e=evidence([donor(),donor("202",pairs=[])])
        r=e.adjustment(TEAM,"101","A Player",.25)
        self.assertAlmostEqual(r["history_delta"],.0125)
        self.assertEqual(r["supported_donors"],1)
        self.assertEqual(r["eligible_donors"],2)

    def test_established_absence_not_new(self):
        e=evidence([donor(status="ESTABLISHED_OUT_PROXY")])
        self.assertEqual(e.adjustment(TEAM,"101","A Player",.2)["history_status"],"NO_NEW_OUT_PROXY")

    def test_donor_team_conflict_and_duplicate(self):
        for e in (evidence(prior={"201":{"name":"Donor 201","team":OPP,"minutes":20}}),
                  evidence([donor(),donor()])):
            self.assertEqual(e.adjustment(TEAM,"101","A Player",.2)["history_status"],"DONOR_PROFILE_CONFLICT")

    def test_pair_conflict_after_valid_pair_discards_support(self):
        e=evidence([donor(),donor("202",pairs=[pair("202",recipient="Wrong Name")])])
        r=e.adjustment(TEAM,"101","A Player",.2)
        self.assertEqual(r["history_status"],"PAIR_IDENTITY_CONFLICT")
        self.assertEqual(r["history_delta"],0)
        self.assertEqual(r["supported_donors"],0)
        self.assertEqual(r["rate_support"]["usage_share"],0)

    def test_uncertain_or_duplicate_recipient(self):
        for pairs,status in (([pair(recipient_report_status="QUESTIONABLE")],"RECIPIENT_REPORT_UNCERTAIN_OR_OUT"),
                             ([pair(),pair()],"AMBIGUOUS_RECIPIENT_PAIR")):
            r=evidence([donor(pairs=pairs)]).adjustment(TEAM,"101","A Player",.2)
            self.assertEqual(r["history_status"],status)
            self.assertEqual(r["history_usage"],.2)

    def test_archive_cutoff_and_ambiguity(self):
        cutoff=datetime(2026,12,28,19,0,0,tzinfo=timezone.utc)
        old="injuries_20261228T185959Z.csv.gz"
        self.assertEqual(choose_snapshot([old,"injuries_20261228T190000Z.csv.gz"],cutoff),(old,cutoff))
        with self.assertRaises(ValueError):
            choose_snapshot([old,"injuries_20261228T185959Z_2.csv.gz"],cutoff)
        with self.assertRaises(ValueError):
            choose_snapshot(["injuries_20261228T190000Z.csv.gz"],cutoff)

    def test_report_hash_mismatch(self):
        t=datetime(2026,12,28,19,tzinfo=timezone.utc)
        with self.assertRaisesRegex(ValueError,"provenance"):
            validate_report({"schema":"rotation_pair_profiles_v1"},{"generated":t.isoformat()},date(2026,12,28),t,{"logs":"hash"})

    def test_latest_rejection_no_older_fallback(self):
        g=OPP+" @ "+TEAM
        old={"policy":POLICY,"eligible":False,"frozen_weight":.25,"mode":"VALID",
             "archive_generated":"2026-12-28T18:00:00Z","date":DATE,
             "game_keys":[g],"rows":[],"history_evidence":{"status":"ARCHIVED_PAIR_EVIDENCE"}}
        new=dict(old,archive_generated="2026-12-28T19:00:00Z",mode="REJECTED_ARCHIVE_NO_GRADED_ROWS")
        r=aggregate([old,new])
        self.assertEqual(r["excluded_games"],{"LATEST_ARCHIVE_REJECTED":1})
        self.assertEqual(r["history_comparison"]["all_matched"]["n"],0)


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixture.UsageTests()
        self.fixture.setUp()

    def hook(self,e):
        f=self.fixture
        return capture_history(e)(f.base,f.player,f.row,tuple(f.row),f.model,
                                  f.quote,calibrate,f.profile,f.adjustment)

    def test_only_usage_inputs_changed(self):
        r=self.hook(evidence())
        f=self.fixture
        self.assertEqual(r["history_status"],"ACTIVE")
        seen=f.model.inputs[-1]
        self.assertEqual(seen["minutes"],r["minutes"]["M2"])
        self.assertAlmostEqual(seen["usage"],.2325)
        self.assertAlmostEqual(seen["usage_pace"],.2325*100/99)
        self.assertEqual(seen["roll5_pts"],15)
        self.assertEqual(f.row["usage"],.25)

    def test_fallback_exact(self):
        for e in (None,evidence([])):
            r=self.hook(e)
            self.assertEqual(r["predictions"]["M2H"],r["predictions"]["M2U0"])
            self.assertEqual(r["probabilities"]["M2H"],r["probabilities"]["M2U0"])


if __name__=="__main__":
    unittest.main()
