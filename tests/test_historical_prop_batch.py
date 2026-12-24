import csv
import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone, timedelta
from historical_prop_batch import plan, run, plan_summary, MANIFEST, FORWARD, CLV, EPOCH, iso, Halt, BATCHES

T=datetime(2026,12,9,0,0,tzinfo=timezone.utc)
DATE="2026-12-08"
GAME="Boston Celtics @ Atlanta Hawks"

def make_entry(pid,stat="PTS",game=GAME,**kw):
    return {"prediction_id":pid,"date":DATE,"game":game,"market":"PROP","decision":"BET",
            "evidence_epoch":EPOCH,"stat":stat,"sportsbook_key":"draftkings","player":"Test Player",
            "side":"OVER","line":19.5,"odds":-110,"market_probability":0.5,
            "prediction_generated_at_utc":iso(T-timedelta(hours=2)),**kw}

class BatchTests(unittest.TestCase):
    def make_plan(self, entries, live=(), dates=None):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for path in (MANIFEST,FORWARD,CLV): (root/path).parent.mkdir(parents=True,exist_ok=True)
            (root/MANIFEST).write_text(json.dumps({"games":[{"date":DATE,"game":GAME,"tip":iso(T),
                      "source_commit":"a"*40,"commit_time":iso(T-timedelta(hours=4)),
                      "forecast_generated_at":iso(T-timedelta(hours=5))}]}))
            (root/FORWARD).write_text("".join(json.dumps(e)+"\n" for e in entries))
            with (root/CLV).open("w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=["prediction_id","date","close_matched"])
                w.writeheader()
                for pid in live: w.writerow({"prediction_id":pid,"date":DATE,"close_matched":"True"})
            return plan(root, dates=dates) if dates is not None else plan(root)

    def test_target_only_qualifying_unmatched_markets(self):
        p=self.make_plan([make_entry("a"),make_entry("b","REB"),make_entry("c","AST"),
                          make_entry("d","PRA",decision="PASS"),make_entry("e","PTS",game="New York Knicks @ Chicago Bulls")],
                         live=["c"])
        self.assertEqual(p["all_entries"],4)
        self.assertEqual(p["target_entries"],2)
        self.assertEqual(p["projected_max_credits"],21)
        self.assertEqual(p["games"][0]["markets"],["player_points","player_rebounds"])
        self.assertEqual({r["reason"] for r in p["skipped"]},{"ALREADY_LIVE_MATCHED","NO_PRE_GAME_FORECAST_SCHEDULE"})

    def test_batch_ranges_do_not_overlap(self):
        early, early_manifest, early_cap = BATCHES["nov27_dec07"]
        late, late_manifest, late_cap = BATCHES["dec08_13"]
        self.assertEqual((early[0], early[-1]), ("2026-11-27", "2026-12-07"))
        self.assertEqual(len(early), 11)
        self.assertFalse(set(early) & set(late))
        self.assertNotEqual(early_manifest, late_manifest)
        self.assertEqual((early_cap, late_cap), (1200, 500))

    def test_selected_date_only(self):
        p=self.make_plan([make_entry("a"),make_entry("b",date="2026-12-10")],dates=(DATE,))
        self.assertEqual(p["dates"],[DATE])
        self.assertEqual(p["target_entries"],1)
        self.assertEqual(p["all_entries"],1)
        self.assertEqual(p["projected_max_credits"],11)

    def test_duplicate_and_late(self):
        with self.assertRaises(ValueError): self.make_plan([make_entry("a"),make_entry("a")])
        p=self.make_plan([make_entry("late",prediction_generated_at_utc=iso(T-timedelta(minutes=10)))])
        self.assertEqual(p["projected_max_credits"],0)
        self.assertEqual(p["skipped"][0]["reason"],"ENTRY_TOO_LATE_OR_UNKNOWN")

    def test_actual_request_and_research_boundary(self):
        p=self.make_plan([make_entry("a")])
        class Fake:
            cap=11
            remaining=15000
            reserved=confirmed=0
            requests=[]
            def get(self,path,params,cost):
                self.requests.append((path,params,cost))
                self.reserved+=cost
                self.confirmed+=cost
                self.remaining-=cost
                e={"id":"event","home_team":"Atlanta Hawks","away_team":"Boston Celtics","commence_time":iso(T)}
                if path=="/events":
                    return {"timestamp":params["date"],"data":[e]}
                self.assertion(params)
                snap=T-timedelta(minutes=20)
                return {"timestamp":iso(snap),"data":{**e,"bookmakers":[{"key":"draftkings","markets":[
                    {"key":"player_points","last_update":iso(snap),"outcomes":[
                    {"name":"Over","description":"Test Player","point":20.5,"price":-110},
                    {"name":"Under","description":"Test Player","point":20.5,"price":-110}]}]}]}}
            def assertion(self,params):
                if params["markets"]!="player_points" or params["bookmakers"]!="draftkings":
                    raise AssertionError(params)
        r=run(p,Fake())
        self.assertEqual(r["summary"]["matched"],1)
        self.assertEqual(r["summary"]["beat_close"],1)
        self.assertFalse(r["promotion_eligible"])
        self.assertEqual(r["summary"]["credits_confirmed"],11)

    def test_cap_stops_before_discovery(self):
        p=self.make_plan([make_entry("a")])
        class Fake:
            cap=10
            remaining=15000
            reserved=confirmed=0
            requests=[]
            def get(self,*args): raise AssertionError("network")
        r=run(p,Fake())
        self.assertEqual(r["halt"],"CREDIT_CAP_BEFORE_GAME")
        self.assertEqual(r["summary"]["matched"],0)
        self.assertEqual(r["summary"]["target_entries"],1)
        self.assertEqual(len(r["comparisons"]),1)

if __name__=="__main__": unittest.main()
