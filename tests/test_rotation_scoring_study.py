import math
import unittest
from datetime import date,timedelta
from research import rotation_scoring_study as r

def teamraw(team,side,day,gid):
    return {"team_location":team,"team_name":"Team","home_away":side,"game_date":day,"game_id":gid,
            "field_goals_made":40,"field_goals_attempted":80,"three_point_field_goals_made":10,
            "three_point_field_goals_attempted":30,"free_throws_made":10,"free_throws_attempted":20,
            "points":100,"offensive_rebounds":8,"turnovers":12}
def players(team,side,day,gid):
    # Ten equal 24-minute players sum to exact team box statistics.
    return [{"team_location":team,"team_name":"Team","home_away":side,"game_date":day,"game_id":gid,
             "player_id":team+str(i),"player_name":team+" Player "+str(i),"position":("G","F","C")[i%3],
             "did_not_play":"False","minutes":24,"fg_made":4,"fg_att":8,"threes_made":1,"threes_att":3,
             "ft_made":1,"ft_att":2,"pts":10} for i in range(10)]
def dataset(n=11):
    ts=[];ps=[]
    for i in range(n):
        day=(date(2026,11,1)+timedelta(days=i)).isoformat();gid=str(i)
        for t,s in (("Alpha","home"),("Beta","away")):
            ts.append(teamraw(t,s,day,gid));ps.extend(players(t,s,day,gid))
    return ts,ps
def ledger(day="2026-11-11",**kw):
    return {"date":day,"phase":"ADJUSTED","home":"Alpha Team","away":"Beta Team","game":"Beta Team @ Alpha Team",
            "prediction_generated_at":day+"T16:00:00Z","recorded_at_utc":day+"T16:01:00Z","tip":day+"T23:00:00Z",
            "pred_total":210,"market_total":205,"injury_feed_healthy":True,"home_out":["Alpha Player 0"],"away_out":[],**kw}
def profiles():
    t,p=dataset();pairs,bad=r.box_index(t,p);h,last,amb=r.histories(pairs,"2026-11-11")
    return r.rotation_profile(h,last,amb,"alphateam"),pairs

class RotationTests(unittest.TestCase):
    def test_exact_box_identity_and_duplicate_rejected(self):
        t,p=dataset(1);pairs,bad=r.box_index(t,p);self.assertEqual(len(pairs),1);self.assertFalse(bad)
        pairs,bad=r.box_index(t,p+[p[0]]);self.assertFalse(pairs);self.assertEqual(bad["incomplete_or_inconsistent_team_player_box_game"],1)
        p[0]["pts"]=9
        pairs,bad=r.box_index(t,p);self.assertFalse(pairs)

    def test_missing_played_minutes_fail_closed(self):
        t,p=dataset(1);p[0]["minutes"]=""
        pairs,bad=r.box_index(t,p);self.assertFalse(pairs)

    def test_240_minutes_conserved_and_out_zero(self):
        prof,_=profiles();pool=prof["players"];self.assertAlmostEqual(sum(p["base"] for p in pool.values()),240)
        for f in (False,True):
            m=r.allocate(pool,{"Alpha0"},f);self.assertAlmostEqual(sum(m.values()),240);self.assertEqual(m["Alpha0"],0)
            self.assertLessEqual(max(m.values()),40)
        self.assertGreater(r.allocate(pool,{"Alpha0"},True)["Alpha3"],r.allocate(pool,{"Alpha0"},True)["Alpha2"])

    def test_simultaneous_multiple_out_deterministic(self):
        prof,_=profiles();pool=prof["players"]
        a=r.allocate(pool,{"Alpha0","Alpha1"},True);b=r.allocate(pool,{"Alpha1","Alpha0"},True)
        self.assertEqual(a,b);self.assertAlmostEqual(sum(a.values()),240);self.assertEqual(a["Alpha0"],0);self.assertEqual(a["Alpha1"],0)

    def test_headroom_gate(self):
        prof,_=profiles();pool=prof["players"]
        self.assertIsNone(r.allocate(pool,{"Alpha"+str(i) for i in range(6)},True))

    def test_no_out_no_delta_and_equal_players_no_scoring_delta(self):
        prof,_=profiles();a,_=r.side_forecast(prof,[]);b,_=r.side_forecast(prof,["Alpha Player 0"])
        self.assertEqual(a["baseline"],a["rotation"])
        self.assertAlmostEqual(b["baseline"]["total"]["pts"],b["rotation"]["total"]["pts"])
        self.assertAlmostEqual(b["baseline"]["scaled_shot_equiv"],b["rotation"]["scaled_shot_equiv"])
        self.assertAlmostEqual(b["rotation"]["total"]["minutes"],240)

    def test_unmatched_and_duplicate_out_fail_closed(self):
        prof,_=profiles()
        self.assertEqual(r.side_forecast(prof,["Unknown"])[1],"unmatched_or_ambiguous_out")
        self.assertEqual(r.side_forecast(prof,["Alpha Player 0","Alpha Player 0"])[1],"unmatched_or_ambiguous_out")

    def test_prolonged_absence_only_residual_minutes(self):
        t,p=dataset(11)
        # Move player 0's last two prior games' entire production/minutes to player 1.
        for gid in ("8","9"):
            x=next(x for x in p if x["game_id"]==gid and x["player_id"]=="Alpha0")
            y=next(x for x in p if x["game_id"]==gid and x["player_id"]=="Alpha1")
            for k in ("minutes","fg_made","fg_att","threes_made","threes_att","ft_made","ft_att","pts"):y[k]+=x[k]
            p.remove(x)
        pairs,_=r.box_index(t,p)
        hist,last,amb=r.histories(pairs,"2026-11-11");prof=r.rotation_profile(hist,last,amb,"alphateam")
        side,_=r.side_forecast(prof,["Alpha Player 0"])
        self.assertAlmostEqual(side["vacancy"],19.2);self.assertEqual(side["prolonged_out"],["Alpha0"]);self.assertFalse(side["new_out"])

    def test_current_and_future_box_not_prediction_input(self):
        t,p=dataset(10);a,_=r.box_index(t,p)
        t,p=dataset(12);b,_=r.box_index(t,p)
        x,_,_=r.forecasts([ledger()],a,["2026-11-11"]);y,_,_=r.forecasts([ledger()],b,["2026-11-11"])
        self.assertEqual(x,y);self.assertFalse(r.grade(x,a));self.assertEqual(len(r.grade(y,b)),1)
        self.assertEqual(r.grade(y,b)[0]["outcomes"]["home"]["out_actually_played"],1)

    def test_leakage_cutoff_eastern_generation(self):
        _,pairs=profiles()
        x,ex,_=r.forecasts([ledger(prediction_generated_at="2026-11-10T02:00:00Z",recorded_at_utc="2026-11-10T02:01:00Z")],pairs,["2026-11-11"])
        self.assertFalse(x);self.assertEqual(ex["missing_prior_rotation_context"],1)

    def test_duplicate_bad_timestamp_and_unhealthy(self):
        _,pairs=profiles()
        for ledger_rows in ([ledger(),ledger()],[ledger(recorded_at_utc="2026-11-12T01:00:00Z")],
                            [ledger(game="other @ Alpha Team")],[ledger(injury_feed_healthy=False)],
                            [ledger(home_out=None)]):
            self.assertFalse(r.forecasts(ledger_rows,pairs,["2026-11-11"])[0])

    def test_market_and_v1_do_not_change_independent_model(self):
        _,pairs=profiles()
        a,_,_=r.forecasts([ledger()],pairs,["2026-11-11"])
        b,_,_=r.forecasts([ledger(pred_total=250,market_total=None)],pairs,["2026-11-11"])
        for k in ("baseline","uniform","rotation"):self.assertEqual(a[0][k],b[0][k])
        self.assertNotEqual(a[0]["v1"],b[0]["v1"])

    def test_position_changes_production_and_budget_is_fixed(self):
        prof,_=profiles();pool=prof["players"]
        pool["Alpha3"]["3pm_pct"]=.6;pool["Alpha2"]["3pm_pct"]=.2
        side,_=r.side_forecast(prof,["Alpha Player 0"])
        self.assertNotAlmostEqual(side["uniform"]["total"]["pts"],side["rotation"]["total"]["pts"])
        self.assertAlmostEqual(side["rotation"]["scaled_shot_equiv"],side["baseline"]["scaled_shot_equiv"])

    def test_exact_timestamp_prop_comparator_and_duplicate_conflict(self):
        _,pairs=profiles();fs,_,_=r.forecasts([ledger()],pairs,["2026-11-11"]);rs=r.grade(fs,pairs)
        record={"date":"2026-11-11","game":ledger()["game"],"market":"PROP","stat":"PTS",
                "player":"Alpha Player 1","model_family_id":"f","evidence_epoch":"e",
                "prediction_generated_at_utc":ledger()["prediction_generated_at"],
                "execution_generated_at_utc":ledger()["prediction_generated_at"],"commence_time":ledger()["tip"],
                "projected_minutes":30,"base_projected_minutes":22,"projection":12}
        out,ex,games=r.matched_prop_rows(rs,{"2026-11-11":[record,record]},"f","e")
        self.assertEqual(games,1);self.assertEqual(len(out),2)
        self.assertEqual(next(x for x in out if x["stat"]=="MIN")["m2"],24)
        self.assertEqual(next(x for x in out if x["stat"]=="PTS")["actual"],10)
        out,ex,_=r.matched_prop_rows(rs,{"2026-11-11":[record,{**record,"projection":13}]},"f","e")
        self.assertEqual(len(out),1);self.assertEqual(ex["invalid_or_conflicting_stat"],1)
        out,ex,_=r.matched_prop_rows(rs,{"2026-11-11":[{**record,"execution_generated_at_utc":"2026-11-11T17:00:00Z"}]},"f","e")
        self.assertFalse(out);self.assertEqual(ex["nonmatching_timestamp_rows"],1)
        self.assertFalse(r.matched_prop_rows(rs,{"2026-11-11":[record]},"wrong","e")[0])

    def test_missing_player_box_counts_against_final_coverage(self):
        t,p=dataset(11);p=[x for x in p if x["game_id"]!="10"]
        pairs,bad=r.box_index(t,p)
        result=r.evaluate([ledger()],pairs,["2026-11-11"],"discovery",bad,r.final_team_keys(t))
        self.assertEqual(result["coverage"][1]["final_box_games"],1)
        self.assertEqual(result["coverage"][1]["complete_team_player_box_games"],0)
        self.assertEqual(result["review_gate"]["affected_coverage"],0)
        self.assertFalse(result["review_gate"]["checks"]["coverage"])

    def test_future_boundary_and_small_gate(self):
        with self.assertRaises(ValueError):r.days("2026-12-21","2026-12-22","prospective")
        with self.assertRaises(ValueError):r.days("2026-12-20","2026-12-22","discovery")
        self.assertEqual(r.days("2026-12-22","2026-12-22","prospective"),["2026-12-22"])
        _,pairs=profiles();report=r.evaluate([ledger()],pairs,["2026-11-11"],"discovery",{})
        self.assertEqual(report["review_gate"]["status"],"HOLD")
        self.assertEqual(report["review_gate"]["affected_coverage"],1)
        self.assertFalse(report["review_gate"]["promotion_authorized"])
        empty=r.evaluate([],pairs,["2026-11-11"],"discovery",{})
        self.assertIsNone(empty["review_gate"]["affected_coverage"])

if __name__=="__main__":unittest.main()
