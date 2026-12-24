import json
import tempfile
import unittest
from pathlib import Path

from research import advanced_metrics_warehouse as w
from research import export_analytics_dashboard as e
from research import refresh_analytics_dashboard as r
from test_advanced_metrics_warehouse import team, players, write


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.raw = self.root / "raw"
        self.raw.mkdir()
        for year in range(2022, 2027):
            self.family(f"hoopr_{year}", [(f"h{year}", f"{year-1}-12-21")])
        self.family("espn_current_2026", [("g1", "2026-12-22")])
        self.previous = self.root / "old"
        db = self.root / "old.sqlite"
        w.build(self.raw, db, "2026-12-23", "a"*40)
        e.export(db, self.previous)
        self.before = {p.name:p.read_bytes() for p in self.previous.iterdir()}

    def family(self, name, games, missing_team=False, missing_player=False):
        ts, ps, gs, ss = [], [], [], []
        family, year = name.rsplit("_", 1)
        for gid, day in games:
            t = [team(gid, day, True), team(gid, day, False)]
            ts.extend(t if not missing_team else t[:1])
            ps.extend(players(t[0]) + players(t[1])[int(missing_player):])
            gs.append({"game_id":gid,"game_date":day,"home_team":"Pistons","away_team":"Celtics",
                       "home_pts":60,"away_pts":60})
            ss.append({"game_id":gid,"game_date":day,"season_type":"2","status":"STATUS_FINAL"})
        for key, rows in (("team_box",ts),("player_box",ps),("games",gs),("schedule",ss)):
            write(self.raw/f"{family}_{key}_{year}.csv",rows)

    def prepare(self):
        return r.prepare(self.raw,self.previous,self.root/"next","2026-12-24","b"*40)

    def final_score(self,gid,day="2026-12-23",score=60):
        write(self.raw/f"scores_{day}.csv",[dict(game_id=gid,game_date=day,status="STATUS_FINAL",
                is_final="True",home_score=score,away_score=60)])

    def test_refresh_changes_current_only(self):
        self.family("espn_current_2026",[("g1","2026-12-22"),("g2","2026-12-23")])
        self.final_score("g2")
        result=self.prepare()
        self.assertEqual(result["changed_partitions"],[(2026,"regular")])
        self.assertEqual(result["total_games"],7)
        self.assertEqual(result["latest_game_date"],"2026-12-23")
        out=self.root/"next"
        m=r.read_json(out/"manifest.json")
        self.assertEqual(m["source_commit"],"b"*40)
        for key,p in r.parts(m).items():
            if key[0]!=2026:
                self.assertEqual(p["source_commit"],"a"*40)
                self.assertEqual(p["as_of_exclusive"],"2026-12-23")
                for scope in r.SCOPES:
                    f=r.asset(out,key,scope)
                    self.assertEqual(f.read_bytes(),self.before[f.name])
                    r.payload(out,m,p,scope)
            else:
                self.assertNotIn("source_commit",p)
                self.assertEqual(len(r.payload(out,m,p,"wowy")),4)
        self.assertEqual(self.before,{p.name:p.read_bytes() for p in self.previous.iterdir()})

    def test_no_change_keeps_every_byte(self):
        self.assertEqual(self.prepare()["changed_partitions"],[])
        self.assertEqual(self.before,{p.name:p.read_bytes() for p in (self.root/"next").iterdir()})

    def test_dropped_final_refuses_candidate(self):
        self.family("espn_current_2026",[("g2","2026-12-23")])
        with self.assertRaisesRegex(ValueError,"Previously published team games missing"):
            self.prepare()
        self.assertFalse((self.root/"next").exists())

    def test_invalid_final_refuses_candidate(self):
        self.family("espn_current_2026",[("g1","2026-12-22")],missing_team=True)
        with self.assertRaisesRegex(ValueError,"missing/invalid final team boxes"):
            self.prepare()
        self.assertFalse((self.root/"next").exists())

    def test_lost_player_refuses_candidate(self):
        self.family("espn_current_2026",[("g1","2026-12-22")],missing_player=True)
        with self.assertRaisesRegex(ValueError,"incomplete|played player missing"):
            self.prepare()
        self.assertFalse((self.root/"next").exists())

    def test_score_side_archive_detects_stale_snapshot(self):
        self.final_score("g2")
        with self.assertRaisesRegex(ValueError,"Final dated score is missing"):
            self.prepare()
        self.assertFalse((self.root/"next").exists())

    def test_score_conflict_refuses_candidate(self):
        self.family("espn_current_2026",[("g1","2026-12-22"),("g2","2026-12-23")])
        self.final_score("g2",score=61)
        with self.assertRaisesRegex(ValueError,"conflicts with Analytics"):
            self.prepare()
        self.assertFalse((self.root/"next").exists())

    def test_reused_provenance_survives_second_refresh(self):
        self.family("espn_current_2026",[("g1","2026-12-22"),("g2","2026-12-23")])
        self.prepare()
        self.family("espn_current_2026",[("g1","2026-12-22"),("g2","2026-12-23"),("g3","2026-12-24")])
        out=self.root/"third"
        r.prepare(self.raw,self.root/"next",out,"2026-12-25","c"*40)
        m=r.read_json(out/"manifest.json")
        self.assertEqual(r.parts(m)[(2025,"regular")]["source_commit"],"a"*40)
        self.assertEqual(m["source_commit"],"c"*40)
        self.assertEqual(m["total_games"],8)


if __name__=="__main__":
    unittest.main()
