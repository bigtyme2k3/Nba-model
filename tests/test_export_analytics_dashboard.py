import gzip
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from research import export_analytics_dashboard as e
from research import advanced_metrics_warehouse as w

class ExportAnalyticsTests(unittest.TestCase):
    def fixture(self,root):
        db=root/'fixture.sqlite'
        with sqlite3.connect(db) as con:
            tc,pc=w.setup(con)
            con.executemany("INSERT INTO metadata VALUES (?,?)",[
                ("version",w.VERSION),("as_of_exclusive","2026-12-23"),("source_commit","a"*40)])
            common={"game_id":"g1","game_date":"2026-12-22","season":2026,"phase":"regular","source":"fixture","team_id":"1","team":"Detroit Pistons","team_abbr":"DET","home_away":"home","opponent_id":"2","opponent":"Boston Celtics","pts":110,"opp_pts":100,"poss":100,"opp_poss":98,"game_minutes":48,"player_context_complete":1}
            t2={**common,"team_id":"2","team":"Boston Celtics","team_abbr":"BOS","home_away":"away","opponent_id":"1","opponent":"Detroit Pistons","pts":100,"opp_pts":110,"poss":98,"opp_poss":100}
            player={**common,"player_id":"p1","player":"Player 1","minutes":30,"pts":20,"ast":5,"reb":4,"three_pm":2}
            w.write_games(con,"team_game",[common,t2],tc,w.TEAM_METRICS)
            w.write_games(con,"player_game",[player],pc,w.PLAYER_METRICS)
            con.executemany("INSERT INTO player_appearance VALUES (?,?,?,?,?,?,?,?,?,?)",[
                ("g1","2026-12-22",2026,"regular","fixture","1","p1","Player 1","played",30),
                ("g1","2026-12-22",2026,"regular","fixture","1","p2","Player 2","did_not_play",None),
                ("g1","2026-12-22",2026,"regular","fixture","1","p3","Player 3","injury_out",None)])
            w.snapshots(con,[common,t2],"team",w.TEAM_METRICS,"2026-12-23")
            w.snapshots(con,[player],"player",w.PLAYER_METRICS,"2026-12-23")
        return db

    def test_export_exact_catalog_roster_and_read_only(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);db=self.fixture(root);before=db.read_bytes();out=root/"export"
            m=e.export(db,out)
            self.assertEqual(m["total_games"],1)
            self.assertEqual(m["metric_count"],120)
            self.assertEqual(m["partitions"][0]["counts"],{"player":1,"team":2})
            self.assertEqual(m["latest_game_date"],"2026-12-22")
            self.assertEqual(db.read_bytes(),before)
            p=json.loads(gzip.decompress((out/"2026-regular-player.json.gz").read_bytes()))
            i=next(i for i,x in enumerate(m["catalog"]["player"]) if x["metric"]=="pts_pg")
            self.assertEqual(p["rows"][0]["windows"]["season"][3][i],[20.,1,1.])
            self.assertEqual(p["rows"][0]["recent"][0][:3],["2026-12-22","Boston Celtics",30.])
            roster=json.loads(gzip.decompress((out/"2026-regular-wowy.json.gz").read_bytes()))
            self.assertEqual(roster["games"][0][9][1][:3],["p2","D",None])
            self.assertEqual(roster["games"][0][9][2][:3],["p3","O",None])
            with self.assertRaises(FileExistsError):e.export(db,out)
    def test_cutoff_fail_closed(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);db=self.fixture(root)
            with sqlite3.connect(db) as con:con.execute("UPDATE player_game SET game_date='2026-12-23'")
            with self.assertRaises(ValueError):e.export(db,root/"export")
            self.assertFalse((root/"export").exists())
    def test_gzip_deterministic(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);db=self.fixture(root)
            e.export(db,root/"a");e.export(db,root/"b")
            for p in (root/"a").iterdir():self.assertEqual(p.read_bytes(),(root/"b"/p.name).read_bytes())

if __name__=="__main__":unittest.main()
