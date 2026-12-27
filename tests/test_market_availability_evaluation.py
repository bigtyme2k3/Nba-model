import copy
import unittest

from market_availability_evaluation import evaluate
from market_availability_monitor import POLICY

DATE="2026-12-26"
HOME="Boston Celtics"
AWAY="Los Angeles Lakers"
TIP="2026-12-26T23:00:00Z"
CLOSE="2026-12-26T22:42:00Z"


def fixtures():
    game={"game":"Los Angeles Lakers @ Boston Celtics", "status":"COMPARED", "schedule_event_id":"1",
          "home_team":HOME,"away_team":AWAY,"scheduled_tip":TIP,"safe_cutoff":TIP,"later_at":CLOSE,
          "player_observations":[{"player":p,"status":s} for p,s in [
              ("Player One","NOT_OBSERVED_REVIEW"),("Player Two","OBSERVED_CLOSE"),
              ("Player Three","OBSERVED_CLOSE"),("Player Four","NOT_OBSERVED_REVIEW"),
              ("Missing Player","NOT_OBSERVED_REVIEW"),("Limited Coverage","INSUFFICIENT_PEER_COVERAGE"),
              ("Zero Minutes","OBSERVED_CLOSE")]],
          "signals":[{"player":"Player Two","type":"CROSS_BOOK_LINE_MOVE","material":True}]}
    rpt={"date":DATE,"policy":POLICY,"research_only":True,"model_override":False,"eligibility_authority":False,"games":[game]}
    score=dict(game_id="1",game_date=DATE,status="STATUS_FINAL",is_final="True",in_progress="False",home_team=HOME,away_team=AWAY)
    def box(name,i,dnp,minutes):
        return dict(game_id="1",game_date=DATE,source="espn_api",team_location="Boston",team_name="Celtics",home_away="home",
                    player_name=name,player_id=str(i),did_not_play=dnp,minutes=minutes,pts="0",reb="0",ast="0")
    boxes=[box("Player One",1,"True","0"),box("Player Two",2,"False","24"),box("Player Three",3,"True",""),
           box("Player Four",4,"False","19"),box("Limited Coverage",6,"True",""),box("Zero Minutes",7,"False","0")]
    audit={"date":DATE,"games":[{"event_id":"1","tip":TIP,"checked_at_utc":"2026-12-26T22:47:00Z","status":"REVIEW_REQUIRED",
            "teams":{"home":{"name":HOME,"injury_status":"REPORTED","injuries":[{"name":"Player One","status":"OUT"},
            {"name":"Player Two","status":"AVAILABLE"}]},"away":{"name":AWAY,"injury_status":"UNVERIFIED","injuries":[]}}}]}
    return [rpt],[score],boxes,audit


class EvaluationTests(unittest.TestCase):
    def test_separate_proxy_and_unknown_labels(self):
        args=fixtures(); original=copy.deepcopy(args); r=evaluate(*args)
        self.assertEqual(r["players"],7)
        self.assertEqual(r["participation_counts"],{"EXPLICIT_DNP":3,"PLAYED":2,"UNKNOWN":1,"ZERO_MINUTES":1})
        d=r["explicit_dnp_proxy"]; self.assertEqual((d["tp"],d["fp"],d["fn"],d["tn"]),(1,1,1,1))
        self.assertEqual(d["unknown_or_nonbinary_label"],2);self.assertEqual(d["insufficient_market_coverage"],1)
        self.assertEqual(d["precision"],0.5); self.assertEqual(d["recall"],0.5)
        i=r["explicit_injury_report_proxy"];self.assertEqual((i["tp"],i["fp"],i["fn"],i["tn"]),(1,0,0,1))
        self.assertEqual(r["material_move_participation"],{"PLAYED":1});self.assertEqual(args,original)
        self.assertTrue(r["observations"][0]["injury_audit_after_market_capture"])

    def test_unverified_and_not_final(self):
        args=fixtures();args[3]["games"][0]["teams"]["home"]["injury_status"]="UNVERIFIED"
        self.assertEqual(evaluate(*args)["injury_report_counts"],{"UNKNOWN":7})
        args[1][0]["is_final"]="False"; r=evaluate(*args);self.assertEqual(r["players"],0)
        self.assertIsNone(r["explicit_dnp_proxy"]["precision"])

    def test_duplicate_names_ids_and_invalid_dnp(self):
        args=fixtures();args[2].append(dict(args[2][0],player_name="Another Name"));args[2][2]["pts"]="1"
        args[2].append(dict(args[2][1],player_id="22"));r=evaluate(*args)
        states={x["player"]:x["participation"] for x in r["observations"]}
        for name in ("Player One","Player Two","Player Three"): self.assertEqual(states[name],"UNKNOWN")

    def test_wrong_team_rejects_and_post_tip_audit_unknown(self):
        args=fixtures();args[2][0]["team_name"]="Nets";args[3]["games"][0]["checked_at_utc"]="2026-12-26T23:01:00Z"
        r=evaluate(*args);self.assertEqual(r["observations"][0]["participation"],"UNKNOWN")
        self.assertEqual(r["injury_report_counts"],{"UNKNOWN":7})

    def test_duplicate_game_rejected_not_counted_twice(self):
        args=fixtures();args[0].append(copy.deepcopy(args[0][0]));r=evaluate(*args)
        self.assertEqual(r["players"],0);self.assertEqual(r["skipped"][0]["reason"],"AMBIGUOUS_GAME_REPORT")

    def test_zero_positive_and_no_alert_precision_undefined(self):
        args=fixtures();args[0][0]["games"][0]["player_observations"]=[{"player":"Player Two","status":"OBSERVED_CLOSE"}]
        r=evaluate(*args)["explicit_dnp_proxy"];self.assertEqual(r["tn"],1)
        self.assertIsNone(r["precision"]);self.assertIsNone(r["recall"])

    def test_no_old_player_population_or_wrong_policy(self):
        args=fixtures();del args[0][0]["games"][0]["player_observations"];self.assertEqual(evaluate(*args)["skipped"][0]["reason"],"NO_MARKET_PLAYER_POPULATION")
        args[0][0]["model_override"]=True
        with self.assertRaises(ValueError):evaluate(*args)


if __name__=="__main__":unittest.main()
