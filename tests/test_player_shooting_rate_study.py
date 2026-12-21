import unittest
from datetime import date,timedelta
from research import player_shooting_rate_study as s

def raw(day,gid,**kw):
    return {"game_date":day,"game_id":str(gid),"player_id":"1","player_name":"Player Alpha",
            "team_location":"Alpha","team_name":"Team","team_abbr":"ALP","home_away":"home","did_not_play":"False",
            "minutes":20,"fg_made":5,"fg_att":10,"threes_made":2,"threes_att":4,"ft_made":2,"ft_att":3,"pts":14,"reb":4,**kw}

def archive(num=12):
    ps=[]
    for i in range(num):
        d=(date(2026,11,1)+timedelta(days=i)).isoformat()
        # Older two games feature lower conversion; recent ten equal counts.
        kw={"fg_made":3,"threes_made":1,"pts":9} if i<2 else {}
        ps.append(raw(d,i,**kw))
    return ps

def execution(day="2026-11-13",**kw):
    return {"date":day,"game":"Beta Team @ Alpha Team","player":"Player Alpha","market":"PROP","stat":"PTS",
            "projection":16,"projected_minutes":30,"base_projected_minutes":22,"model_family_id":"family",
            "model_artifact_id":"artifact","evidence_epoch":"epoch","projected_role":"STARTER",
            "prediction_generated_at_utc":day+"T16:00:00Z","execution_generated_at_utc":day+"T16:01:00Z","commence_time":day+"T23:00:00Z",**kw}

def target():
    r=raw("2026-11-13","target")
    other=raw("2026-11-13","target",player_id="2",player_name="Player Beta",team_location="Beta",team_abbr="BET",home_away="away")
    return r,other

class TestShootingStudy(unittest.TestCase):
    def test_recent_rate_identity_and_season_conversion(self):
        z=s.rates(archive())
        self.assertAlmostEqual(z["recent_pts"],14/20)
        self.assertAlmostEqual(z["recent_threes"],2/20)
        self.assertAlmostEqual(z["reb_rate"],4/20)
        self.assertLess(z["season_pts"],z["recent_pts"])
        self.assertLess(z["season_threes"],z["recent_threes"])
        self.assertAlmostEqual(z["attempt_rates"]["fga"],.5)

    def test_no_prior_attempts_contribution_zero_not_fake_conversion(self):
        rows=[raw((date(2026,11,1)+timedelta(days=i)).isoformat(),i,fg_made=3,fg_att=6,
                  threes_made=0,threes_att=0,ft_made=0,ft_att=0,pts=6) for i in range(5)]
        z=s.rates(rows)
        self.assertEqual(z["recent_threes"],0)
        self.assertIsNone(z["season_conversion"]["3pa"])
        self.assertAlmostEqual(z["season_pts"],.3)

    def test_minimum_prior_and_no_imputed_missing_counts(self):
        self.assertIsNone(s.rates(archive(4)))
        r=archive(5);r[0]["minutes"]=19
        self.assertIsNone(s.rates(r))
        r=archive(12);r[0]["fg_att"]=""
        z=s.rates(r)
        self.assertNotIn("recent_pts",z)
        self.assertIn("reb_rate",z)

    def test_duplicate_player_game_or_date_fails_closed(self):
        rs=archive()
        with self.assertRaises(ValueError):s.index_history(rs+[rs[0]])
        with self.assertRaises(ValueError):s.index_history(rs+[{**rs[0],"game_id":"other"}])

    def test_latest_valid_snapshot_and_no_conflict_fallback(self):
        a=execution();b=execution(execution_generated_at_utc="2026-11-13T17:01:00Z",prediction_generated_at_utc="2026-11-13T17:00:00Z",base_projected_minutes=24)
        rows,ex,n=s.latest_snapshots([a,b,b],"2026-11-13","family","epoch")
        self.assertEqual(n,1)
        self.assertEqual(next(iter(rows.values()))["base"],24)
        c={**b,"base_projected_minutes":25}
        rows,ex,_=s.latest_snapshots([a,b,c],"2026-11-13","family","epoch")
        self.assertFalse(rows);self.assertEqual(ex["invalid_or_conflicting_minutes"],1)

    def test_wrong_latest_family_and_artifact_conflict(self):
        a=execution();b=execution(execution_generated_at_utc="2026-11-13T17:01:00Z",prediction_generated_at_utc="2026-11-13T17:00:00Z",model_family_id="other")
        rows,ex,_=s.latest_snapshots([a,b],"2026-11-13","family","epoch")
        self.assertFalse(rows)
        rows,ex,_=s.latest_snapshots([a,{**a,"model_artifact_id":"other"}],"2026-11-13","family","epoch")
        self.assertFalse(rows);self.assertEqual(ex["conflicting_snapshot_identity"],1)

    def test_no_posttip_or_inconsistent_clock(self):
        for row in [execution(execution_generated_at_utc="2026-11-14T00:00:00Z"),
                    execution(prediction_generated_at_utc="2026-11-13T17:00:00Z"),
                    execution(commence_time="2026-11-14T23:00:00Z")]:
            self.assertFalse(s.latest_snapshots([row],"2026-11-13","family","epoch")[0])

    def test_stat_conflict_only_affected_category_and_duplicate_book(self):
        a=execution();b=execution(stat="THREES",projection=2)
        rows,ex,_=s.latest_snapshots([a,a,b,{**b,"projection":3}],"2026-11-13","family","epoch")
        self.assertEqual(next(iter(rows.values()))["stats"],{"PTS":16})
        self.assertEqual(ex["conflicting_invalid_stat_THREES"],1)

    def test_full_archive_actual_verified_and_dnp_excluded(self):
        r,o=target();h,full,names=s.index_history(archive()+[r,o])
        rows,diag,_=s.evaluate_day("2026-11-13",[r,o],[execution()],h,full,names,"family","epoch")
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]["actual"],14);self.assertEqual(rows[0]["m2_minutes"],24)
        self.assertAlmostEqual(rows[0]["m2_recent"],16.8);self.assertAlmostEqual(rows[0]["m2_v1_rate"],12.8)
        self.assertEqual(len(diag),1)
        changed={**r,"pts":15}
        rows,_,ex=s.evaluate_day("2026-11-13",[changed,o],[execution()],h,full,names,"family","epoch")
        self.assertFalse(rows);self.assertEqual(ex["exclusions"]["invalid_or_conflicting_actual_PTS"],1)
        dnp={**r,"did_not_play":"True","minutes":0}
        self.assertFalse(s.evaluate_day("2026-11-13",[dnp,o],[execution()],h,full,names,"family","epoch")[0])

    def test_same_day_future_outcomes_never_change_predictions(self):
        r,o=target();h1,f1,n1=s.index_history(archive()+[r,o])
        change={**r,"fg_made":7,"pts":18}
        future=raw("2026-11-14","future",fg_made=8,pts=20)
        h2,f2,n2=s.index_history(archive()+[change,o,future])
        a,_,_=s.evaluate_day("2026-11-13",[r,o],[execution()],h1,f1,n1,"family","epoch")
        b,_,_=s.evaluate_day("2026-11-13",[change,o],[execution()],h2,f2,n2,"family","epoch")
        for k in s.SHOOT_ARMS:self.assertEqual(a[0][k],b[0][k])
        self.assertNotEqual(a[0]["actual"],b[0]["actual"])

    def test_generation_eastern_cutoff_strict(self):
        r,o=target();h,f,n=s.index_history(archive()+[r,o])
        x=execution(prediction_generated_at_utc="2026-11-12T02:00:00Z",execution_generated_at_utc="2026-11-12T02:01:00Z")
        rows,_,_=s.evaluate_day("2026-11-13",[r,o],[x],h,f,n,"family","epoch")
        self.assertEqual(rows[0]["prior_cutoff"],"2026-11-11")
        self.assertEqual(rows[0]["season_games"],10)

    def test_prior_team_and_name_ambiguity_fail_closed(self):
        r,o=target();prior=archive()
        prior[-1]={**prior[-1],"team_location":"Gamma","team_abbr":"GAM"}
        h,f,n=s.index_history(prior+[r,o])
        self.assertFalse(s.evaluate_day("2026-11-13",[r,o],[execution()],h,f,n,"family","epoch")[0])
        prior=archive()+[raw("2026-11-10","extra",player_id="3",team_location="Gamma",team_abbr="GAM")]
        h,f,n=s.index_history(prior+[r,o])
        self.assertFalse(s.evaluate_day("2026-11-13",[r,o],[execution()],h,f,n,"family","epoch")[0])

    def test_reb_independent_of_invalid_shooting_rate(self):
        r,o=target();prior=archive();prior[0]["fg_att"]=""
        h,f,n=s.index_history(prior+[r,o])
        rows,_,_=s.evaluate_day("2026-11-13",[r,o],[execution(),execution(stat="REB",projection=5)],h,f,n,"family","epoch")
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]["stat"],"REB")
        self.assertAlmostEqual(rows[0]["m2_recent"],4.8)

    def test_baseline_followup_cannot_promote_on_discovery(self):
        rows=[{"date":(date(2026,12,22)+timedelta(days=i)).isoformat(),"actual":10,
               **{k:12 for k in s.REB_ARMS},"base_recent":10} for i in range(14) for _ in range(36)]
        overall=s.summarize(rows,"REB");c=s.BASELINE_FOLLOWUP["REB"]
        paired={k:s.interval(rows,c,k) for k in s.REB_ARMS if k!=c}
        baseline={**overall,"paired":{c:paired}}
        self.assertEqual(s.gate(baseline,"REB",c,"discovery")["status"],"HOLD")
        g=s.gate(baseline,"REB",c,"prospective")
        self.assertEqual(g["status"],"REVIEW_REQUIRED");self.assertFalse(g["promotion_authorized"])

    def test_boundaries_and_gate(self):
        with self.assertRaises(ValueError):s.calendar("2026-12-21","2026-12-22","prospective")
        with self.assertRaises(ValueError):s.calendar("2026-12-20","2026-12-22","discovery")
        market={"date":"2026-12-22","actual":10,**{k:12 for k in s.REB_ARMS}};market["m2_recent"]=10
        summary=s.summarize([market],"REB")
        self.assertEqual(s.gate(summary,"REB","m2_recent","prospective")["status"],"HOLD")
        rows=[{**market,"date":(date(2026,12,22)+timedelta(days=i)).isoformat()} for i in range(14) for _ in range(36)]
        summ=s.summarize(rows,"REB")
        g=s.gate(summ,"REB","m2_recent","prospective")
        self.assertEqual(g["status"],"REVIEW_REQUIRED");self.assertFalse(g["promotion_authorized"])
        self.assertEqual(s.gate(summ,"REB","m2_recent","discovery")["status"],"HOLD")

if __name__=="__main__":unittest.main()
