import unittest
from datetime import date,timedelta
from research import offensive_efficiency_study as e


def raw(team,side,day,gid,**overrides):
    r={"game_id":gid,"game_date":day,"team_location":team,"team_name":"Team","home_away":side,
       "points":108,"field_goals_made":40,"field_goals_attempted":88,
       "three_point_field_goals_made":12,"three_point_field_goals_attempted":34,
       "free_throws_made":16,"free_throws_attempted":20,"offensive_rebounds":10,"turnovers":13}
    return {**r,**overrides}


def make_pairs():
    rows=[]
    for i in range(12):
        d=(date(2026,11,1)+timedelta(days=i)).isoformat()
        for j in range(5):
            h,a=("Alpha","Beta") if j==0 else (f"Home{j}",f"Away{j}")
            rows.extend([raw(h,"home",d,f"{i}-{j}"),raw(a,"away",d,f"{i}-{j}")])
    return rows


def ledger(day="2026-11-14",**kwargs):
    r={"date":day,"phase":"ADJUSTED","home":"Alpha Team","away":"Beta Team",
       "game":"Beta Team @ Alpha Team","prediction_generated_at":day+"T16:00:00Z",
       "recorded_at_utc":day+"T16:01:00Z","tip":day+"T23:00:00Z","pred_total":213,
       "market_total":215,"injury_feed_healthy":True,"home_vac_minutes":20,"away_vac_minutes":15}
    return {**r,**kwargs}


class TestEfficiency(unittest.TestCase):
    def test_box_identity_and_volume(self):
        b=e.box_counts(raw("Alpha","home","2026-11-01","a"))
        self.assertAlmostEqual(b["poss"],99.8)
        r=e.pooled([e.Box("2026-11-01","a","alpha",b)])
        self.assertAlmostEqual(e.factor_ppp(r),108/99.8)
        self.assertIsNone(e.box_counts(raw("Alpha","home","2026-11-01","a",points=107)))
        self.assertIsNone(e.box_counts(raw("Alpha","home","2026-11-01","a",three_point_field_goals_made=35)))
        self.assertIsNone(e.box_counts(raw("Alpha","home","2026-11-01","a",turnovers=None)))

    def test_reject_duplicate_and_ambiguous_team_date(self):
        rs=[raw("Alpha","home","2026-11-01","a"),raw("Beta","away","2026-11-01","a")]
        pairs,invalid=e.paired_boxes(rs+[rs[0]])
        self.assertEqual(len(pairs),0)
        self.assertEqual(invalid["incomplete_or_duplicate_box_game"],1)
        pairs,invalid=e.paired_boxes(rs+[raw("Alpha","home","2026-11-01","b"),raw("Other","away","2026-11-01","b")])
        self.assertEqual(len(pairs),0)
        self.assertEqual(invalid["ambiguous_team_date_game"],2)

    def test_pool_counts_not_average_of_percentages(self):
        b1=e.box_counts(raw("Alpha","home","2026-11-01","a"))
        b2=e.box_counts(raw("Alpha","home","2026-11-02","b",three_point_field_goals_attempted=24))
        r=e.pooled([e.Box("2026-11-01","a","alpha",b1),e.Box("2026-11-02","b","alpha",b2)])
        self.assertAlmostEqual(r["three_pct"],24/58)

    def test_matchup_ft_offense_only_and_clips(self):
        self.assertAlmostEqual(e.matchup({"ft_pct":.8},{"ft_pct":.2},{"ft_pct":.6},"ft_pct"),.75)
        self.assertAlmostEqual(e.matchup({"three_pct":.8},{"three_pct":.8},{"three_pct":.3},"three_pct"),1)
        self.assertAlmostEqual(e.matchup({"tov_rate":.01},{"tov_rate":.01},{"tov_rate":.3},"tov_rate"),0)

    def test_identical_efficiency_recovers_scoring(self):
        pairs,_=e.paired_boxes(make_pairs())
        c=e.prior_context(pairs,"2026-11-14","alphateam","betateam")
        f=e.forecast_from_context(c,"alphateam","betateam",210)
        for k in ("midpoint_total","direct_total","factor_total"):
            self.assertAlmostEqual(f[k],216)
        self.assertAlmostEqual(f["factor_blend"],213)

    def test_same_day_future_box_outcomes_never_change_forecast(self):
        rs=make_pairs()
        original,_=e.paired_boxes(rs)
        modified,_=e.paired_boxes(rs+[raw("Alpha","home","2026-11-14","x",points=118,field_goals_made=45),
                                     raw("Beta","away","2026-11-14","x"),
                                     raw("Alpha","home","2026-11-15","y"),raw("Beta","away","2026-11-15","y")])
        a,_,_=e.forecast_rows([ledger()],original,["2026-11-14"])
        b,_,_=e.forecast_rows([ledger()],modified,["2026-11-14"])
        self.assertEqual(a,b)
        self.assertEqual(e.grade(a,original),[])
        self.assertEqual(e.grade(b,modified)[0]["actual"],226)

    def test_cutoff_is_generation_eastern_day(self):
        pairs,_=e.paired_boxes(make_pairs())
        r=ledger(prediction_generated_at="2026-11-13T02:00:00Z",
                 recorded_at_utc="2026-11-13T02:01:00Z")
        # Eastern November 12 means only eleven days, 55 league games, lower than minimum.
        rows,ex,_=e.forecast_rows([r],pairs,["2026-11-14"])
        self.assertEqual(rows,[])
        self.assertEqual(ex["missing_or_invalid_prior_context"],1)

    def test_invalid_ledger_timestamp_duplicate_or_mismatch(self):
        pairs,_=e.paired_boxes(make_pairs())
        for records in [[ledger(),ledger()],
                        [ledger(recorded_at_utc="2026-11-15T00:00:00Z")],
                        [ledger(prediction_generated_at="2026-11-14T17:00:00Z")],
                        [ledger(game="Other @ Alpha Team")],
                        [ledger(tip="2026-11-15T23:00:00Z")]]:
            rows,ex,_=e.forecast_rows(records,pairs,["2026-11-14"])
            self.assertFalse(rows)
            self.assertEqual(ex["invalid_or_ambiguous_ledger_record"],len(records))

    def test_market_line_has_no_effect_and_missing_health_unknown(self):
        pairs,_=e.paired_boxes(make_pairs())
        a,_,_=e.forecast_rows([ledger()],pairs,["2026-11-14"])
        b,_,_=e.forecast_rows([ledger(market_total=None,injury_feed_healthy=False)],pairs,["2026-11-14"])
        self.assertEqual(b[0]["vacancy_group"],"unknown")
        self.assertEqual(a[0]["vacancy_group"],"30_or_more")
        for k in e.PREDICTIONS:
            self.assertEqual(a[0][k],b[0][k])

    def test_e2_full_season_changes_only_conversion_and_prediction(self):
        rs=make_pairs()
        # Oldest two Alpha games have materially different 2P conversion.
        for r in rs:
            if r["team_location"]=="Alpha" and r["game_date"] in ("2026-11-01","2026-11-02"):
                r["field_goals_made"]=45;r["points"]=118
        pairs,_=e.paired_boxes(rs)
        rows,_,_=e.forecast_rows([ledger()],pairs,["2026-11-14"])
        r=rows[0]
        self.assertNotEqual(r["home_factor_rates"]["two_pct"],r["home_stable_rates"]["two_pct"])
        for side in ("home","away"):
            for k in r[side+"_factor_rates"]:
                if k not in ("two_pct","three_pct"):
                    self.assertEqual(r[side+"_factor_rates"][k],r[side+"_stable_rates"][k])
        self.assertAlmostEqual(r["stable_blend"],.5*r["v1"]+.5*r["stable_total"])

    def test_e2_conversion_loss_uses_attempts_and_same_observations(self):
        rows=[{"shot_outcomes":{"home":{"two_pct":[8,10],"three_pct":[2,5]},"away":{"two_pct":[2,10],"three_pct":[0,0]}},
               "home_factor_rates":{"two_pct":.5,"three_pct":.5},"away_factor_rates":{"two_pct":.5,"three_pct":.5},
               "home_stable_rates":{"two_pct":.8,"three_pct":.4},"away_stable_rates":{"two_pct":.2,"three_pct":.5}}]
        score=e.shot_logloss(rows)
        self.assertEqual(score["two_pct"]["attempts"],20)
        self.assertEqual(score["three_pct"]["attempts"],5)
        self.assertLess(score["two_pct"]["log_loss"]["e2"],score["two_pct"]["log_loss"]["e1"])
        self.assertLess(score["three_pct"]["log_loss"]["e2"],score["three_pct"]["log_loss"]["e1"])

    def test_hindsight_bridge_sums_to_exact_individual_team_error(self):
        original=e.Box("2026-11-01","a","alpha",e.box_counts(raw("Alpha","home","2026-11-01","a")))
        actual=e.Box("2026-11-02","b","alpha",e.box_counts(raw("Alpha","home","2026-11-02","b",points=118,field_goals_made=45)))
        b=e.efficiency_bridge(e.pooled([original]),actual)
        self.assertAlmostEqual(sum(b["components"].values()),10/99.8)
        self.assertAlmostEqual(b["components"]["two_point_conversion"],10/99.8)
        for key,val in b["components"].items():
            if key!="two_point_conversion":
                self.assertAlmostEqual(val,0)

    def test_dates_enforce_discovery_and_prospective_boundary(self):
        with self.assertRaises(ValueError):
            e.day_range("2026-12-21","2026-12-22","prospective")
        with self.assertRaises(ValueError):
            e.day_range("2026-12-20","2026-12-22","discovery")
        self.assertEqual(e.day_range("2026-12-22","2026-12-22","prospective"),["2026-12-22"])

    def test_failed_gate_small_sample_and_missing_forecast(self):
        rs=make_pairs()+[raw("Alpha","home","2026-11-14","x"),raw("Beta","away","2026-11-14","x")]
        pairs,_=e.paired_boxes(rs)
        report=e.evaluate([ledger()],pairs,["2026-11-14"],"discovery")
        self.assertEqual(report["by_phase"]["ADJUSTED"]["overall"]["n"],1)
        self.assertEqual(report["by_phase"]["EARLY"]["overall"]["n"],0)
        self.assertEqual(report["review_gate"]["status"],"HOLD")
        self.assertEqual(report["e2_review_gate"]["status"],"HOLD")
        self.assertEqual(report["by_phase"]["ADJUSTED"]["e2"]["n"],1)
        self.assertEqual(report["review_gate"]["matched_coverage"],1)
        empty=e.evaluate([],pairs,["2026-11-14"],"discovery")
        self.assertIsNone(empty["review_gate"]["matched_coverage"])
        self.assertEqual(empty["coverage"][1]["final_games_without_ledger"],1)

    def test_gate_pass_only_requires_review_not_promotion(self):
        rows=[]
        for i in range(21):
            d=(date(2026,12,22)+timedelta(days=i)).isoformat()
            for _ in range(8):
                r={"date":d,"actual":220,"actual_ppp":2.2,"actual_pace":100,"pace":100,
                   "midpoint_ppp":2.3,"direct_ppp":2.3,"factor_ppp":2.2,"line":225}
                r.update({k:230 for k in e.PREDICTIONS})
                r["factor_blend"]=220
                rows.append(r)
        s=e.summary(rows)
        c=[{"phase":"ADJUSTED","ledger_covered_final_games":len(rows)}]
        g=e.gate(s,c,"prospective")
        self.assertEqual(g["status"],"REVIEW_REQUIRED")
        self.assertFalse(g["promotion_authorized"])
        self.assertEqual(e.gate(s,c,"discovery")["status"],"HOLD")
        # Missing coverage cannot silently qualify.
        c[0]["ledger_covered_final_games"]=200
        self.assertEqual(e.gate(s,c,"prospective")["status"],"HOLD")


if __name__=="__main__":
    unittest.main()
