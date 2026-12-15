import unittest
from datetime import datetime, timedelta, timezone
from historical_prop_pilot import Client, Halt, quotes, compare, snapshot_valid, match_event
T=datetime(2026,12,15,0,0,tzinfo=timezone.utc)
class HistoricalTests(unittest.TestCase):
    def test_budget(self):
        c=Client("unused",560,3000, opener=lambda *_a,**_k: self.fail("network"))
        with self.assertRaises(Halt): c.get("/events",{"date":"x"},1)
        self.assertEqual(c.reserved,0)
        c=Client("unused",1,16000, opener=lambda *_a,**_k: self.fail("network"))
        with self.assertRaises(Halt): c.get("/events/x/odds",{"date":"x"},50)
    def test_unknown_request_no_retry(self):
        def broken(*a,**k): raise TimeoutError()
        c=Client("unused",560,16000,opener=broken)
        with self.assertRaises(Halt): c.get("/events/x/odds",{"date":"x"},50)
        self.assertEqual(c.reserved,50)
        self.assertEqual(len(c.requests),1)
    def test_window(self):
        requested=T-timedelta(minutes=18)
        self.assertTrue(snapshot_valid({"timestamp":(T-timedelta(minutes=20)).isoformat()},requested,T))
        self.assertFalse(snapshot_valid({"timestamp":(T-timedelta(minutes=5)).isoformat()},requested,T))
        self.assertFalse(snapshot_valid({"timestamp":None},requested,T))
    def test_pair_and_entry_time(self):
        snap=T-timedelta(minutes=20)
        payload={"bookmakers":[{"key":"draftkings","markets":[{"key":"player_points","last_update":snap.isoformat(),"outcomes":[
            {"name":"Over","description":"Test Player","point":20.5,"price":-110},
            {"name":"Under","description":"Test Player","point":20.5,"price":-110}]}]}]}
        paired=quotes(payload,snap)
        e={"sportsbook_key":"draftkings","player":"Test Player","stat":"PTS","side":"OVER","line":19.5,"odds":-110,
           "prediction_generated_at_utc":(T-timedelta(hours=2)).isoformat()}
        r=compare(e,paired,snap)
        self.assertTrue(r["close_matched"])
        self.assertEqual(r["line_clv"],1)
        self.assertTrue(r["beat_close"])
        self.assertFalse(compare({**e,"prediction_generated_at_utc":T.isoformat()},paired,snap)["close_matched"])
        self.assertFalse(compare({**e,"sportsbook_key":"fanduel"},paired,snap)["close_matched"])
        payload["bookmakers"][0]["markets"][0]["outcomes"].pop()
        self.assertFalse(quotes(payload,snap))
    def test_ambiguous_identity(self):
        e={"id":"test","home_team":"Boston Celtics","away_team":"Washington Wizards","commence_time":T.isoformat()}
        self.assertIsNotNone(match_event([e],"Boston Celtics","Washington Wizards",T))
        self.assertIsNone(match_event([e,{**e,"id":"other"}],"Boston Celtics","Washington Wizards",T))
