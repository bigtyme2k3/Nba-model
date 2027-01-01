import csv
import gzip
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from rotation_pair_profiles import PairProfiles, archived_snapshot, daily_profiles, slate_scope, starter_value

DAY=date(2027,1,1)
TEAM="Boston Celtics"


def fixture():
    rows=[]
    for j in range(12):
        dt=pd.Timestamp("2026-12-01")+pd.Timedelta(days=j)
        donor=j not in (4,5,6,7)
        vals={1:30,2:20,3:34,4:32,5:31,6:28,7:27,8:21,9:17} if donor else {2:30,3:38,4:36,5:35,6:32,7:29,8:23,9:17}
        for i,m in vals.items():
            rows.append(dict(game_id=str(j),game_date=dt,team=TEAM,player_id=str(i),
                             key=f"p{i}",player=f"P{i}",actual_minutes=m,
                             starter_observed=float(i==2 and not donor),pts=m/2,reb=4,
                             ast=3,threes=2,pra=None,fga=m/3,fta=2,threes_att=m/5,usage_actual=.2))
    return pd.DataFrame.from_records(rows)


def append_rows(logs, rows):
    return pd.DataFrame.from_records(logs.to_dict("records")+rows)


class PairTests(unittest.TestCase):
    def test_same_frozen_minutes_contrast(self):
        h=PairProfiles(fixture(),DAY)
        p=h.pair(TEAM,"1","2")["contrasts"]["without_all"]["metrics"]["minutes"]
        original=h.history.pair(TEAM,"1","2")
        self.assertEqual((p["with_n"],p["without_n"]),(8,4))
        self.assertEqual(p["difference"],original["raw_lift"])
        self.assertAlmostEqual(p["shrunken_difference"],original["lift"])

    def test_separate_first_and_continuing_nonappearance_support(self):
        p=PairProfiles(fixture(),DAY).pair(TEAM,"1","2")["contrasts"]
        self.assertEqual(p["without_first_observed"]["without_positive_appearance_n"],1)
        self.assertEqual(p["without_first_observed"]["metrics"]["minutes"]["status"],"INSUFFICIENT_SAMPLE")
        self.assertEqual(p["without_continuing"]["without_positive_appearance_n"],3)
        self.assertEqual(p["without_continuing"]["metrics"]["minutes"]["status"],"SUPPORTED")

    def test_per36_distinguishes_minutes_from_rates(self):
        p=PairProfiles(fixture(),DAY).pair(TEAM,"1","2")["contrasts"]["without_all"]["metrics"]
        self.assertEqual(p["pts"]["difference"],5)
        self.assertEqual(p["pts"]["per36_difference"],0)
        self.assertEqual(p["threes_att"]["difference"],2)
        self.assertAlmostEqual(p["threes_att"]["per36_difference"],0)
        self.assertEqual(p["starter_rate"]["difference"],1)
        self.assertEqual(p["pra"]["difference"],5)
        self.assertNotIn("with_per36",p["starter_rate"])

    def test_missing_stats_not_zero_and_metric_specific_support(self):
        logs=fixture()
        logs.loc[(logs.player_id=="2") & logs.game_id.isin(["4","5"]),"pts"]=None
        p=PairProfiles(logs,DAY).pair(TEAM,"1","2")["contrasts"]["without_all"]["metrics"]
        self.assertEqual(p["minutes"]["without_n"],4)
        self.assertEqual(p["pts"]["without_n"],2)
        self.assertEqual(p["pts"]["status"],"INSUFFICIENT_SAMPLE")
        self.assertEqual(p["pra"]["status"],"INSUFFICIENT_SAMPLE")
        self.assertNotIn("without_mean",p["pts"])

    def test_optional_three_point_attempts_missing_not_zero(self):
        logs=fixture().drop(columns=["threes_att"])
        p=PairProfiles(logs,DAY).pair(TEAM,"1","2")["contrasts"]["without_all"]["metrics"]["threes_att"]
        self.assertEqual(p["with_n"],0)
        self.assertEqual(p["status"],"INSUFFICIENT_SAMPLE")
        self.assertNotIn("with_mean",p)

    def test_opportunity_rate_windows_complete_and_exposure_weighted(self):
        result=PairProfiles(fixture(),DAY).recent_opportunity_rates(TEAM,"2")
        self.assertEqual(result["5"]["n"],5)
        self.assertEqual(result["10"]["n"],10)
        self.assertEqual(result["20"]["n"],12)
        self.assertAlmostEqual(result["10"]["per36"]["fga"],12)
        self.assertAlmostEqual(result["10"]["per36"]["threes_att"],7.2)
        self.assertIsNone(result["20"]["per36"]["ast"])

    def test_recent_rate_does_not_skip_missing_latest_or_use_future_rows(self):
        logs=fixture()
        logs.loc[(logs.player_id=="2") & (logs.game_id=="11"),"ast"]=None
        h=PairProfiles(logs,DAY)
        result=h.recent_opportunity_rates(TEAM,"2")
        self.assertIsNone(result["5"]["per36"]["ast"])
        self.assertIsNotNone(result["5"]["per36"]["reb"])
        future=append_rows(logs,[dict(r,game_id="99",game_date=pd.Timestamp(DAY)) for r in logs[logs.game_id=="3"].to_dict("records")])
        self.assertEqual(result,PairProfiles(future,DAY).recent_opportunity_rates(TEAM,"2"))

    def test_recent_rate_trade_bound_and_shot_identity(self):
        logs=fixture()
        logs.loc[(logs.player_id=="2") & (logs.game_id=="11"),"threes_att"]=50
        result=PairProfiles(logs,DAY).recent_opportunity_rates(TEAM,"2")
        self.assertIsNone(result["5"]["per36"]["fga"])
        self.assertIsNone(result["5"]["per36"]["threes_att"])
        traded=append_rows(logs,[dict(logs.iloc[1],team="Miami Heat",game_id="98",game_date=pd.Timestamp("2026-12-08"))])
        result=PairProfiles(traded,DAY).recent_opportunity_rates(TEAM,"2")
        self.assertLess(result["5"]["n"],5)
        self.assertIsNone(result["5"]["per36"]["reb"])

    def test_unknown_starter_not_false(self):
        logs=fixture()
        logs.loc[(logs.player_id=="2") & logs.game_id.isin(["4","5"]),"starter_observed"]=None
        p=PairProfiles(logs,DAY).pair(TEAM,"1","2")["contrasts"]["without_all"]["metrics"]["starter_rate"]
        self.assertEqual(p["without_n"],2)
        self.assertEqual(p["status"],"INSUFFICIENT_SAMPLE")
        self.assertIsNone(starter_value(None))
        self.assertEqual(starter_value("False"),0)

    def test_future_and_same_day_rows_excluded(self):
        logs=fixture()
        orig=PairProfiles(logs,DAY).pair(TEAM,"1","2")
        new=append_rows(logs,[dict(r,game_id="99",game_date=pd.Timestamp(DAY)) for r in logs[logs.game_id=="4"].to_dict("records")])
        self.assertEqual(orig,PairProfiles(new,DAY).pair(TEAM,"1","2"))

    def test_invalid_previous_game_does_not_establish_new_absence(self):
        logs=fixture()
        logs=logs[~((logs.game_id=="3")&(logs.player_id=="3"))]
        p=PairProfiles(logs,DAY).pair(TEAM,"1","2")
        self.assertEqual(p["unknown_previous_without_team_games"],1)
        self.assertEqual(p["contrasts"]["without_first_observed"]["without_positive_appearance_n"],0)
        self.assertEqual(p["contrasts"]["without_all"]["without_positive_appearance_n"],4)

    def test_trade_bounds_pair(self):
        logs=fixture()
        traded=append_rows(logs,[dict(logs.iloc[0],team="Miami Heat",game_id="98",game_date=pd.Timestamp("2026-12-08"))])
        p=PairProfiles(traded,DAY).pair(TEAM,"1","2")["contrasts"]["without_all"]["metrics"]["minutes"]
        self.assertEqual(p["without_n"],0)
        self.assertEqual(p["status"],"INSUFFICIENT_SAMPLE")

    def test_ambiguous_name_rejected(self):
        logs=fixture()
        logs.loc[logs.player_id=="3","key"]="p2"
        self.assertIsNone(PairProfiles(logs,DAY).pair(TEAM,"1","2"))

    def test_incomplete_game_does_not_count(self):
        logs=fixture()
        logs=logs[~((logs.game_id=="4")&(logs.player_id=="3"))]
        p=PairProfiles(logs,DAY).pair(TEAM,"1","2")["contrasts"]["without_all"]
        self.assertEqual(p["without_team_games"],3)
        self.assertEqual(p["without_positive_appearance_n"],3)


class SnapshotTests(unittest.TestCase):
    def write(self,path,row):
        with gzip.open(path,"wt",encoding="utf-8") as f:
            writer=csv.DictWriter(f,fieldnames=list(row))
            writer.writeheader()
            writer.writerow(row)

    def row(self):
        return dict(game_date=str(DAY),team="",player="P1",player_id="",severity="OUT",
                    is_out="True",scraped_at="2027-01-01T15:00:00.123Z",source="fixture")

    def test_snapshot_second_bound_and_status_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"injuries_20270101T150000Z.csv.gz"
            self.write(path,self.row())
            with self.assertRaises(ValueError):
                archived_snapshot(path,DAY,datetime(2027,1,1,15,0,0,tzinfo=timezone.utc))
            cutoff=datetime(2027,1,1,15,0,2,tzinfo=timezone.utc)
            frame,_=archived_snapshot(path,DAY,cutoff)
            self.assertEqual(frame.iloc[0].severity,"OUT")
            self.write(path,dict(self.row(),is_out="False"))
            frame,_=archived_snapshot(path,DAY,cutoff)
            self.assertEqual(frame.iloc[0].severity,"CONFLICT")
            for r in (dict(self.row(),game_date="2026-12-31"),dict(self.row(),scraped_at="2027-01-01T15:00:02Z"),dict(self.row(),source="")):
                self.write(path,r)
                with self.assertRaises(ValueError):
                    archived_snapshot(path,DAY,cutoff)

    def test_daily_profiles_descriptive_and_same_team(self):
        logs=fixture()
        logs["starter"]=logs.starter_observed.eq(1.)
        logs["position"]="G"
        logs["ts_pct_actual"]=.55
        logs["pra"]=logs.pts+logs.reb+logs.ast
        f={"date":str(DAY),"generated":"2027-01-01T15:00:02Z","games":[
            {"away":{"name":TEAM},"home":{"name":"Miami Heat"},"tip":"2027-01-01T20:00:00Z"}]}
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"injuries_20270101T150000Z.csv.gz"
            self.write(path,self.row())
            r=daily_profiles(logs,f,path)
            self.assertEqual(r["donor_status_counts"],{"NEW_OUT_PROXY":1})
            self.assertEqual(r["donors"][0]["donor"],"P1")
            self.assertGreater(r["supported_minutes_pairs"]["without_all"],0)
            self.assertFalse(r["model_override"])
            self.assertFalse(r["membership_verified"])
            self.assertNotIn("recent_opportunity_rates",r)
            extended=daily_profiles(logs,f,path,include_rates=True)
            rates=extended.pop("recent_opportunity_rates")
            self.assertEqual(extended,r)
            self.assertEqual(rates["windows"],[5,10,20])
            self.assertEqual(rates["schema"],"prior_rate_windows_v1")
            self.assertIn("2",{v["player_id"] for v in rates["players"]})

    def test_scope_pre_tip_only_and_eastern_date(self):
        f={"date":str(DAY),"generated":"2027-01-01T15:00:00Z","games":[
            {"away":{"name":TEAM},"home":{"name":"Miami Heat"},"tip":"2027-01-01T20:00:00Z"},
            {"away":{"name":"Dallas Mavericks"},"home":{"name":"Houston Rockets"},"tip":"2027-01-01T14:00:00Z"}]}
        self.assertEqual(slate_scope(f)[2],{TEAM,"Miami Heat"})
        f["generated"]="2027-01-01T02:00:00Z"
        with self.assertRaises(ValueError):
            slate_scope(f)


if __name__=="__main__":
    unittest.main()
