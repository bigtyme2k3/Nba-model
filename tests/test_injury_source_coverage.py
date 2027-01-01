import copy
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from injury_source_coverage import audit, latest_captures, team_diagnostic

DAY = date(2026,12,29)
CHECKED = datetime(2026,12,29,23,47,tzinfo=timezone.utc)
TIP = CHECKED+timedelta(minutes=13)


def capture():
    home = {"id":"1","code":"ATL","name":"Atlanta Hawks","injury_status":"REPORTED",
            "injury_source":"ESPN_TEAM_ENDPOINT","injuries":[{"name":"Alice","player_id":"23","status":"OUT"}]}
    away = {"id":"4","code":"CHI","name":"Chicago Bulls","injury_status":"UNVERIFIED","injuries":[]}
    h = {"league_result":"EMPTY","fallback":{"result":"POSITIVE","received_at_utc":CHECKED.isoformat(),"named_rows":1},
         "reported":True,"final_result":"POSITIVE","source":"ESPN_TEAM_ENDPOINT","named_rows":1}
    a = {"league_result":"MISSING_GROUP","fallback":{"result":"MISSING_TEAM_ID","received_at_utc":CHECKED.isoformat(),"named_rows":0},
         "reported":False,"final_result":"NO_REPORT","source":None,"named_rows":0}
    return {"date":str(DAY),"checked_at_utc":CHECKED.isoformat(),
            "source_receipts":{"initial_scoreboard_at_utc":(CHECKED-timedelta(seconds=3)).isoformat(),
                "league_attempt_completed_at_utc":(CHECKED-timedelta(seconds=2)).isoformat(),
                "lineups_attempt_completed_at_utc":(CHECKED-timedelta(seconds=1)).isoformat(),
                "final_scoreboard_at_utc":CHECKED.isoformat()},
            "injury_evidence":{"schema_version":2,"teams":{"1":h,"4":a}},
            "games":[{"event_id":"7","tip":TIP.isoformat(),"checked_at_utc":CHECKED.isoformat(),
                      "teams":{"home":home,"away":away}}]}


class CoverageTests(unittest.TestCase):
    def test_positive_report_and_unknown_are_separate(self):
        p=capture()
        self.assertEqual(team_diagnostic(p,p["games"][0]["teams"]["home"],CHECKED),
                         ("POSITIVE_SCOPED_REPORT","POSITIVE"))
        self.assertEqual(team_diagnostic(p,p["games"][0]["teams"]["away"],CHECKED),
                         ("UNVERIFIED","MISSING_TEAM_ID"))

    def test_no_upgrades_for_legacy(self):
        p=capture()
        del p["injury_evidence"]
        self.assertEqual(team_diagnostic(p,p["games"][0]["teams"]["home"],CHECKED),
                         ("LEGACY_NO_V2_DIAGNOSTICS",None))

    def test_receipts_must_precede_final_check(self):
        p=capture()
        home=p["games"][0]["teams"]["home"]
        p["injury_evidence"]["teams"]["1"]["fallback"]["received_at_utc"]=(CHECKED+timedelta(seconds=1)).isoformat()
        self.assertEqual(team_diagnostic(p,home,CHECKED)[0],"INVALID_DIAGNOSTICS")

    def test_empty_conflicting_or_advisory_report_rejected(self):
        for rows in ([],[{"name":"Alice","status":"OUT","identity_basis":"NAME_MATCH"}],
                     [{"name":"Alice","status":"OUT"},{"name":"Alice","status":"AVAILABLE"}]):
            p=capture()
            home=p["games"][0]["teams"]["home"]
            home["injuries"]=rows
            p["injury_evidence"]["teams"]["1"]["named_rows"]=len(rows)
            p["injury_evidence"]["teams"]["1"]["fallback"]["named_rows"]=len(rows)
            self.assertEqual(team_diagnostic(p,home,CHECKED)[0],"INVALID_DIAGNOSTICS")

    def test_capture_ties_and_tip_conflicts_not_silently_resolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            d=root/"data/tracking/final_availability"/str(DAY)
            d.mkdir(parents=True)
            p=capture()
            (d/"a.json").write_text(json.dumps(p))
            (d/"b.json").write_text(json.dumps(p))
            self.assertEqual(len(latest_captures(root,DAY)[0]),1)
            q=copy.deepcopy(p)
            q["games"][0]["tip"]=(TIP+timedelta(minutes=1)).isoformat()
            (d/"c.json").write_text(json.dumps(q))
            self.assertEqual(latest_captures(root,DAY)[0],[])

    def test_separate_execution_and_capture_denominators(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            d=root/"data/tracking/final_availability"/str(DAY)
            d.mkdir(parents=True)
            (d/"a.json").write_text(json.dumps(capture()))
            e=root/"data/tracking/execution_daily"
            e.mkdir()
            rows=[{"date":str(DAY),"game":g,"capture_class":"PRETIP_EXECUTION",
                   "commence_time":TIP.isoformat(),"execution_generated_at_utc":(TIP-timedelta(minutes=45)).isoformat()}
                  for g in ("Chicago Bulls @ Atlanta Hawks","Boston Celtics @ Miami Heat")]
            (e/f"{DAY}.json").write_text(json.dumps({"rows":rows}))
            report=audit(root,DAY,DAY)
            self.assertEqual(report["coverage"]["execution_games"],2)
            self.assertEqual(report["coverage"]["final_games_matched_execution"],1)
            self.assertEqual(report["coverage"]["team_captures"],2)
            self.assertEqual(report["coverage"]["POSITIVE_SCOPED_REPORT"],1)
            self.assertEqual(report["fallback_results"],{"MISSING_TEAM_ID":1,"POSITIVE":1})


if __name__=="__main__":
    unittest.main()
