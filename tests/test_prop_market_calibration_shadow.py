import json
import unittest
from datetime import datetime, timedelta, timezone
from research.prop_market_calibration_shadow import (
    read_rows, training_rows, fit, blend, score_fold, summarize, EVIDENCE_EPOCH,
)
FAMILY="test-family"
T=datetime(2026,12,8,14,tzinfo=timezone.utc)

def sample(pid, day="2026-12-08", tip=None, pred=None, grade=None, **kw):
    tip=tip or T+timedelta(hours=7)
    pred=pred or T
    grade=grade or tip+timedelta(hours=3)
    return dict(prediction_id=pid,date=day,market="PROP",stat="PTS",side="OVER",
        evidence_epoch=EVIDENCE_EPOCH,model_family_id=FAMILY,model_artifact_id="artifact",
        market_source="the-odds-api",sportsbook_key="draftkings",odds=-110,
        decision="PASS",outcome="WIN",raw_model_probability=.8,market_probability=.5,
        prediction_generated_at_utc=pred.isoformat(),commence_time=tip.isoformat(),
        graded_at_utc=grade.isoformat(),**kw)

def read(entries, asof=T+timedelta(days=2)):
    return read_rows([json.dumps(r) for r in entries],FAMILY,asof)

class ShadowTests(unittest.TestCase):
    def test_delayed_grade_not_trainable(self):
        prev_tip=T-timedelta(hours=12)
        a=sample("known","2026-12-07",prev_tip,T-timedelta(days=1),T-timedelta(hours=6))
        b=sample("late-grade","2026-12-07",prev_tip,T-timedelta(days=1),T+timedelta(hours=1))
        current=sample("today")
        rows,_=read([a,b,current])
        self.assertEqual([r["prediction_id"] for r in training_rows(rows,"2026-12-08",T)],["known"])

    def test_invalid_metadata_and_duplicate(self):
        a=sample("a"); bad={**a,"prediction_id":"b","sportsbook_key":"novig"}
        wrong={**a,"prediction_id":"c","model_family_id":"other"}
        late={**a,"prediction_id":"d","prediction_generated_at_utc":a["commence_time"]}
        invalid={**a,"prediction_id":"e","market_probability":1.0}
        rows,reasons=read([a,bad,wrong,late,invalid])
        self.assertEqual(len(rows),1)
        self.assertEqual(reasons,{"INVALID_EXACT_PRICE_OR_METADATA":1,"LATE_UNKNOWN_OR_FUTURE_ENTRY":1,"INVALID_PROBABILITY":1})
        with self.assertRaises(ValueError):read([a,a])

    def test_future_outcome_retains_input_for_cutoff_not_training(self):
        a=sample("a",grade=T+timedelta(days=3))
        rows,reasons=read([a])
        self.assertEqual(len(rows),1)
        self.assertFalse(rows[0]["_settled"])
        self.assertEqual(reasons["NO_KNOWN_BINARY_OUTCOME_AS_OF"],1)

    def test_fit_minimums_and_correct_arms(self):
        self.assertFalse(fit([])["eligible"])
        train=[]
        for day in range(6):
            d=T-timedelta(days=7-day)
            # Same raw model signal, opposite results by stat.
            for i in range(40):
                for stat, outcome in [("PTS","WIN"),("REB","LOSS")]:
                    r=sample(f"{day}-{i}-{stat}",d.date().isoformat(),d+timedelta(hours=7),d,d+timedelta(hours=10))
                    train.append({**r,"stat":stat,"outcome":outcome})
        rows,_=read(train+[sample("test"),{**sample("test-reb"),"stat":"REB","outcome":"LOSS"}])
        tr=training_rows(rows,"2026-12-08",T)
        info,scores=score_fold(rows,tr,{"2026-12-08"},T)
        self.assertEqual(info["per_stat"]["PTS"]["shrink"],1)
        self.assertEqual(info["per_stat"]["REB"]["shrink"],0)
        self.assertEqual(info["pooled"]["shrink"],0)
        self.assertEqual(len(scores),2)
        self.assertEqual(summarize(scores)["status"],"INSUFFICIENT_EVIDENCE")
        self.assertEqual(blend({"market_probability":.5,"raw_model_probability":.8},1),.75)

    def test_zero_shrink_not_claimed_as_edge(self):
        rows=[{"date":f"2026-12-{d:02d}","shrink":0,"scores":{a:{"brier":.25,"log_loss":.7}
                for a in ("market","raw","pooled","per_stat")}} for d in range(1,6) for _ in range(10)]
        self.assertEqual(summarize(rows)["status"],"TIED_MARKET_NO_EDGE")

if __name__=="__main__":unittest.main()
