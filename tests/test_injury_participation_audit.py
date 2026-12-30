import csv
import gzip
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import injury_participation_audit as a

DAY = date(2026, 12, 29)
TIP = datetime(2026, 12, 30, 0, tzinfo=timezone.utc)
AWAY, HOME = "Chicago Bulls", "Atlanta Hawks"
C = ("123", AWAY, "alice")
ROW = dict(game_date=str(DAY), player="Alice", player_id="", team="", severity="OUT",
           scraped_at=(TIP-timedelta(minutes=46)).isoformat())
BOX = dict(game_date=str(DAY), game_id="1", team_location="Chicago", team_name="Bulls",
           home_away="away", player_id="123", player_name="Alice", did_not_play="False", minutes="20")


class ParticipationAuditTests(unittest.TestCase):
    def test_cutoff_includes_only_known_pregame_snapshots(self):
        cutoff = TIP-timedelta(minutes=45)
        fresh = (cutoff-timedelta(seconds=1), "a", [ROW])
        future = (cutoff+timedelta(seconds=1), "b", [dict(ROW, severity="AVAILABLE")])
        self.assertEqual(a.select_snapshot([fresh, future], cutoff), ("FRESH", [ROW]))
        self.assertEqual(a.select_snapshot([future], cutoff)[0], "MISSING")
        self.assertEqual(a.select_snapshot([fresh], TIP+timedelta(hours=2))[0], "STALE")
        self.assertEqual(a.select_snapshot([(cutoff,"old",[dict(ROW,scraped_at=(cutoff-timedelta(hours=3)).isoformat())])], cutoff)[0], "STALE")

    def test_archive_precision_and_future_row_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            d = root/"data/raw/injury_snapshots"/str(DAY)
            d.mkdir(parents=True)
            taken = TIP-timedelta(minutes=45)
            p=d/f"injuries_{taken.strftime('%Y%m%dT%H%M%SZ')}.csv.gz"
            def write(row):
                with gzip.open(p,"wt",newline="") as f:
                    w=csv.DictWriter(f,fieldnames=list(row)); w.writeheader(); w.writerow(row)
            write(dict(ROW,scraped_at=(taken+timedelta(microseconds=500)).isoformat()))
            items,rejected=a.snapshots(root,DAY)
            self.assertEqual(rejected,0)
            self.assertEqual(items[0][0],taken+timedelta(seconds=1))
            self.assertEqual(a.select_snapshot(items,taken)[0],"MISSING")
            write(dict(ROW,scraped_at=(taken+timedelta(seconds=2)).isoformat()))
            self.assertEqual(a.snapshots(root,DAY),([],1))

    def test_ambiguous_snapshot_ties(self):
        ts=TIP-timedelta(minutes=46)
        self.assertEqual(a.select_snapshot([(ts,"a",[ROW]),(ts,"b",[dict(ROW,severity="QUESTIONABLE")])],TIP-timedelta(minutes=45))[0],"CONFLICT")

    def test_status_is_not_clearance(self):
        self.assertEqual(a.report_status([],C),("UNLISTED_UNVERIFIED","NONE"))
        self.assertEqual(a.report_status([ROW],C),("OUT","NAME_ONLY_ADVISORY"))
        self.assertEqual(a.report_status([dict(ROW,team="CHI",player_id="123")],C),("OUT","TEAM_SCOPED"))
        for rows in ([ROW,dict(ROW,severity="QUESTIONABLE")],[dict(ROW,team="ATL")],[dict(ROW,player_id="222")],[dict(ROW,player="Other",player_id="123")]):
            self.assertEqual(a.report_status(rows,C),("CONFLICT","NONE"))

    def test_no_future_roster_and_trade(self):
        prior=dict(game_date="2026-12-20",team=AWAY,player_id="123",player="Alice")
        self.assertEqual(a.prior_candidates([prior,dict(prior,game_date=str(DAY),team=HOME)],DAY),[C])
        self.assertEqual(a.prior_candidates([prior,dict(prior,game_date="2026-12-28",team=HOME)],DAY),[("123",HOME,"alice")])
        self.assertEqual(a.prior_candidates([prior,dict(prior,player_id="999")],DAY),[])
        self.assertEqual(a.prior_candidates([prior,dict(prior,team=HOME)],DAY),[])

    def test_schedule_rejects_late_and_conflicting_times(self):
        r=dict(date=str(DAY),game=f"{AWAY} @ {HOME}",commence_time=TIP.isoformat(),
               execution_generated_at_utc=(TIP-timedelta(minutes=45)).isoformat(),capture_class="PRETIP_EXECUTION")
        self.assertEqual(a.schedules([r,r],DAY),({(AWAY,HOME):TIP},0))
        self.assertEqual(a.schedules([dict(r,execution_generated_at_utc=TIP.isoformat())],DAY),({},0))
        self.assertEqual(a.schedules([r,dict(r,commence_time=(TIP+timedelta(minutes=10)).isoformat())],DAY),({},1))

    def test_missing_and_zero_not_explicit_dnp(self):
        self.assertEqual(a.outcome_for([BOX],C),"PLAYED")
        self.assertEqual(a.outcome_for([],C),"UNKNOWN")
        self.assertEqual(a.outcome_for([dict(BOX,minutes="0")],C),"UNKNOWN")
        self.assertEqual(a.outcome_for([dict(BOX,minutes="",did_not_play="True")],C),"DNP_EXPLICIT")
        self.assertEqual(a.outcome_for([dict(BOX,did_not_play="True")],C),"UNKNOWN")
        self.assertEqual(a.outcome_for([BOX,dict(BOX,player_name="Other")],C),"UNKNOWN")
        self.assertEqual(a.outcome_for([dict(BOX,player_id="999")],C),"UNKNOWN")

    def test_box_identity_needs_both_exact_teams(self):
        other=dict(BOX,team_location="Atlanta",team_name="Hawks",home_away="home")
        self.assertEqual(a.box_games([BOX,other],DAY)[(AWAY,HOME)][0],"1")
        self.assertEqual(a.box_games([BOX],DAY),{})
        self.assertEqual(a.box_games([BOX,other,dict(BOX,game_id="2"),dict(other,game_id="2")],DAY),{})

    def test_final_capture_window_and_conflicting_tips(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            d=root/"data/tracking/final_availability"/str(DAY)
            d.mkdir(parents=True)
            def write(name,when,tip):
                g=dict(event_id="1",tip=tip.isoformat(),checked_at_utc=when.isoformat(),teams={"away":{"name":AWAY},"home":{"name":HOME}})
                (d/name).write_text(json.dumps(dict(date=str(DAY),checked_at_utc=when.isoformat(),games=[g])))
            write("a.json",TIP-timedelta(minutes=13),TIP)
            write("late.json",TIP-timedelta(minutes=2),TIP)
            self.assertEqual(a.final_captures(root,DAY)[(AWAY,HOME)][0],TIP-timedelta(minutes=13))
            write("b.json",TIP-timedelta(minutes=12),TIP+timedelta(minutes=5))
            self.assertEqual(a.final_captures(root,DAY),{})

    def test_unknown_bounds(self):
        self.assertEqual(a.summarize({"PLAYED":2,"DNP_EXPLICIT":1,"UNKNOWN":1})["played_rate_bounds"],[.5,.75])
        self.assertIsNone(a.summarize({"UNKNOWN":1})["played_rate_known"])


if __name__ == "__main__":
    unittest.main()
