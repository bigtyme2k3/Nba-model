import csv
import importlib.util
import math
import sqlite3
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

P=Path(__file__).resolve().parents[1]/"research"/"advanced_metrics_warehouse.py"
spec=importlib.util.spec_from_file_location("advanced_metrics_warehouse",P)
w=importlib.util.module_from_spec(spec);sys.modules[spec.name]=w;spec.loader.exec_module(w)

def metric(scope,name):
    return next(m for m in (w.TEAM_METRICS if scope=="team" else w.PLAYER_METRICS) if m.name==name)

def team(gid,day,home):
    return {"game_id":gid,"game_date":day,"team_id":"1" if home else "2",
            "team_name":"Pistons" if home else "Celtics","team_location":"Detroit" if home else "Boston",
            "team_abbreviation":"DET" if home else "BOS","home_away":"home" if home else "away",
            "points":60,"pts":60,"field_goals_made":25,"field_goals_attempted":50,
            "three_point_field_goals_made":5,"three_point_field_goals_attempted":20,
            "free_throws_made":5,"free_throws_attempted":5,"offensive_rebounds":5,
            "defensive_rebounds":15,"rebounds":20,"assists":10,"steals":5,"blocks":5,"turnovers":5,"fouls":10}

def players(t):
    rows=[]
    for i in range(5):
        rows.append({k:t[k] for k in ("game_id","game_date","team_name","team_location","home_away")}|{
            "team_abbr":t["team_abbreviation"],"player_id":t["team_id"]+str(i),"player_name":"Player "+t["team_id"]+str(i),
            "position":"G","starter":"True","did_not_play":"False","minutes":48,"pts":12,"fg_made":5,"fg_att":10,
            "threes_made":1,"threes_att":4,"ft_made":1,"ft_att":1,"oreb":1,"dreb":3,"reb":4,"ast":2,
            "stl":1,"blk":1,"tov":1,"plus_minus":0})
    return rows

def write(p,rows):
    with p.open("w",newline="") as f:
        c=csv.DictWriter(f,fieldnames=list(rows[0]));c.writeheader();c.writerows(rows)

class TestMetrics(unittest.TestCase):
    def test_shooting_identity(self):
        r=w.derived(w.counts(team("a","2026-12-22",True)))
        self.assertTrue(w.scoring_valid(r))
        self.assertAlmostEqual(metric("team","efg_pct").pool([r])[0],55)
        self.assertAlmostEqual(metric("team","ts_pct").pool([r])[0],100*60/(2*(50+.44*5)))
        self.assertEqual(metric("team","three_pa_rate").pool([r])[0],40)
        self.assertFalse(w.scoring_valid({**r,"pts":61}))
        self.assertIsNone(w.counts({**team("a","2026-12-22",True),"pts":61})["pts"])
    def test_pooled_not_game_mean(self):
        m=metric("player","fg_pct")
        self.assertEqual(m.pool([{"fgm":1,"fga":1},{"fgm":0,"fga":9}]),(10.,2,10.))
        self.assertEqual(metric("player","ast_tov").pool([{"ast":5,"tov":0},{"ast":3,"tov":2}]),(4.,2,2.))
        self.assertEqual(metric("player","ast_tov").pool([{"ast":5,"tov":0}]),(None,1,0.))
        self.assertEqual(m.pool([{"fgm":None,"fga":10},{"fgm":1,"fga":1}]),(100.,1,1.))
    def test_opponent_defensive_possession_denominator(self):
        row={"pts":120,"poss":100,"opp_pts":100,"opp_poss":95}
        self.assertAlmostEqual(metric("team","off_rating").pool([row])[0],120)
        self.assertAlmostEqual(metric("team","def_rating").pool([row])[0],10000/95)
        self.assertAlmostEqual(metric("team","net_rating").pool([row])[0],120-10000/95)
    def test_schedule_fail_closed(self):
        day="2026-12-22"
        rows=[{"game_id":str(i),"game_date":d,"season_type":ph,"status":s} for i,(d,ph,s) in enumerate([
            (day,"2","STATUS_FINAL"),(day,"5","STATUS_FINAL"),(day,"3","STATUS_FINAL"),(day,"1","STATUS_FINAL"),
            (day,"2","STATUS_SCHEDULED"),("2026-12-23","2","STATUS_FINAL"),("2025-12-22","2","STATUS_FINAL")])]
        ex=Counter();res=w.allowed_schedule(rows,"2026-12-23",2026,ex)
        self.assertEqual(set(res),{"0","1","2"})
        self.assertEqual(res["1"][2],"play_in")
    def test_unpaired_or_conflicting_team(self):
        ts=[team("a","2026-12-22",True),team("a","2026-12-22",False)]
        g={"game_date":"2026-12-22","home_team":"Pistons","away_team":"Celtics","home_pts":61,"away_pts":60}
        self.assertIsNone(w.valid_team_pair("a",ts,g,{},g["game_date"],2026,"regular","test",Counter()))
        self.assertIsNone(w.valid_team_pair("a",ts[:1],g,{},g["game_date"],2026,"regular","test",Counter()))
    def test_player_incomplete_context(self):
        ts=[team("a","2026-12-22",True),team("a","2026-12-22",False)]
        g={"game_date":"2026-12-22","home_team":"Pistons","away_team":"Celtics","home_pts":60,"away_pts":60}
        out=w.valid_team_pair("a",ts,g,{},g["game_date"],2026,"regular","test",Counter())
        roster,_=w.roster_rows(players(ts[0])[:-1]+players(ts[1]),out,Counter())
        w.set_duration(out,roster,{},Counter())
        p=roster["1"][0]
        self.assertIsNone(p["team_shot_events_on_est"])
        self.assertEqual(metric("player","pts_pm").pool([p])[0],.25)
        self.assertIsNone(metric("player","game_score_pg").pool([p])[0])
    def test_distribution(self):
        n,avg,sd,cv,med,q1,q3,iqr,skew,lag=w.distribution([1,2,3,4,5])
        self.assertEqual((n,avg,med,q1,q3,iqr),(5,3,3,2,4,2))
        self.assertAlmostEqual(sd,math.sqrt(2.5));self.assertAlmostEqual(skew,0);self.assertAlmostEqual(lag,1)
        self.assertIsNone(w.distribution([1,None,2,None,3])[9])
    def test_end_to_end_cutoff_no_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);raw=root/"raw";raw.mkdir()
            ts=[];ps=[];gs=[];ss=[]
            for gid,day in [("first","2026-12-22"),("future","2026-12-23")]:
                t=[team(gid,day,True),team(gid,day,False)];ts.extend(t);ps.extend(players(t[0])+players(t[1]))
                gs.append({"game_id":gid,"game_date":day,"home_team":"Pistons","away_team":"Celtics","home_pts":60,"away_pts":60})
                ss.append({"game_id":gid,"game_date":day,"season_type":"2","status":"STATUS_FINAL"})
            for k,rs in (("team_box",ts),("player_box",ps),("games",gs),("schedule",ss)):
                write(raw/f"espn_current_{k}_2026.csv",rs)
            db=root/"test.sqlite";r=w.build(raw,db,"2026-12-23","fixture",(),2026)
            self.assertEqual(r["counts"]["team_game"],2);self.assertEqual(r["counts"]["player_game"],10)
            self.assertEqual(r["integrity_check"],"ok")
            with sqlite3.connect(db) as c:
                self.assertEqual(c.execute("SELECT DISTINCT game_id FROM player_game").fetchall(),[("first",)])
                self.assertEqual(c.execute("SELECT DISTINCT game_minutes FROM team_game").fetchall(),[(48.,)])
                self.assertEqual(c.execute("SELECT DISTINCT source FROM team_game").fetchall(),[("espn_current_2026",)])
                self.assertEqual(c.execute("SELECT COUNT(*) FROM profile_metric WHERE observed_games=1 AND metric='pts_pg'").fetchone()[0],30)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM player_game WHERE usage_box_est_pct IS NOT NULL").fetchone()[0],10)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM player_game WHERE game_score_pg IS NOT NULL").fetchone()[0],0)
            with self.assertRaises(FileExistsError):w.build(raw,db,"2026-12-23","fixture",(),2026)
            with self.assertRaises(ValueError):w.build(raw,raw/"should_not_write.sqlite","2026-12-23","fixture",(),2026)
if __name__=="__main__":unittest.main()
