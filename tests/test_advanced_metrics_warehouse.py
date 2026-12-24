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
class TestInjuryReconciliation(unittest.TestCase):
    def db(self):
        con=sqlite3.connect(":memory:");tc,pc=w.setup(con)
        def game(gid,day,tid,name,ab):
            return {"game_id":gid,"game_date":day,"season":2026,"phase":"regular","source":"fixture","team_id":tid,"team":name,"team_abbr":ab,"home_away":"home","opponent_id":"9","opponent":"Other","pts":100,"opp_pts":90,"poss":100,"opp_poss":100}
        rows=[game(f"g{i}",f"2026-12-{10+i:02d}","1","Phoenix Suns","PHX") for i in range(1,6)]+[game("t6","2026-12-16","2","Boston Celtics","BOS")]
        w.write_games(con,"team_game",rows,tc,w.TEAM_METRICS)
        app=lambda gid,day,tid,p,n,a:(gid,day,2026,"regular","fixture",tid,p,n,a,None)
        con.executemany("INSERT INTO player_appearance VALUES (?,?,?,?,?,?,?,?,?,?)",[
            app("g1","2026-12-11","1","b1","Dillon Brooks","played"),app("g4","2026-12-14","1","b1","Dillon Brooks","played"),
            app("g1","2026-12-11","1","t1","Traded Guy","played"),app("t6","2026-12-16","2","t1","Traded Guy","played"),
            app("g1","2026-12-11","1","x1","Same Name","played"),app("g1","2026-12-11","1","x2","Same-Name","played"),
            app("g3","2026-12-13","1","d1","Bench Player","did_not_play"),app("g1","2026-12-11","1","d1","Bench Player","played")])
        return con
    def rep(self,day,name,**k):
        return {"game_date":day,"player":name,"team":"","status":"Out","injury_type":"INJURY_STATUS_OUT","scraped_at":day+"T23:00:00+00:00","report_file":f"injuries_{day}.csv",**k}
    def test_fills_only_box_score_gaps(self):
        con=self.db();ex=Counter()
        reports=[self.rep("2026-12-12","Dillon Brooks"),self.rep("2026-12-13","Dillon Brooks"),self.rep("2026-12-11","Dillon Brooks"),
                 self.rep("2026-12-12","Traded Guy"),self.rep("2026-12-12","Same Name"),self.rep("2026-12-12","Nobody Here"),
                 self.rep("2026-12-13","Bench Player"),self.rep("2026-12-20","Dillon Brooks"),self.rep("2026-12-15","Dillon Brooks"),
                 self.rep("2026-12-12","Dillon Brooks",team="BOS")]
        self.assertEqual(w.reconcile_injuries(con,reports[:-1],ex),3)
        got=con.execute("SELECT game_id,player_id,team_id,reported_minutes FROM player_appearance WHERE appearance='injury_out' ORDER BY game_id").fetchall()
        # Dec 15 has no later appearance; the earlier Suns stint still identifies the team.
        self.assertEqual(got,[("g2","b1","1",None),("g3","b1","1",None),("g5","b1","1",None)])
        self.assertEqual(ex["injury_out_but_box_played"],1);self.assertEqual(ex["injury_team_ambiguous"],1)
        self.assertEqual(ex["injury_name_ambiguous"],1);self.assertEqual(ex["injury_name_unmatched"],1)
        self.assertEqual(ex["injury_already_in_box"],1);self.assertEqual(ex["injury_no_team_game"],1)
        self.assertEqual(con.execute("SELECT appearance FROM player_appearance WHERE game_id='g1' AND player_id='b1'").fetchone(),("played",))
        self.assertEqual(con.execute("SELECT COUNT(*) FROM injury_absence").fetchone(),(len(got),))
        ex2=Counter();con2=self.db();w.reconcile_injuries(con2,reports[-1:],ex2)
        self.assertEqual(ex2["injury_team_conflict"],1)
    def test_report_filter(self):
        with tempfile.TemporaryDirectory() as td:
            raw=Path(td)
            base={"team":"","player_id":"","position":"F","injury_type":"","detail":"","return_date":"","source":"espn_league"}
            write(raw/"injuries_2026-12-20.csv",[
                {**base,"game_date":"2026-12-20","player":"Dillon Brooks","status":"Out","severity":"OUT","is_out":"True","scraped_at":"2026-12-21T01:52:02+00:00"},
                {**base,"game_date":"2026-12-20","player":"Day Guy","status":"Day-To-Day","severity":"QUESTIONABLE","is_out":"False","scraped_at":"2026-12-21T01:52:02+00:00"},
                {**base,"game_date":"2026-12-19","player":"Wrong Date","status":"Out","severity":"OUT","is_out":"True","scraped_at":"2026-12-21T01:52:02+00:00"},
                {**base,"game_date":"2026-12-20","player":"Stale Copy","status":"Out","severity":"OUT","is_out":"True","scraped_at":"2026-12-10T01:52:02+00:00"}])
            write(raw/"injuries_2026-12-23.csv",[{**base,"game_date":"2026-12-23","player":"After Cutoff","status":"Out","severity":"OUT","is_out":"True","scraped_at":"2026-12-24T01:00:00+00:00"}])
            write(raw/"injuries_historical.csv",[{**base,"game_date":"2026-12-20","player":"Not Daily","status":"Out","severity":"OUT","is_out":"True","scraped_at":"2026-12-21T01:00:00+00:00"}])
            rows,files,ex=w.injury_reports(raw,"2026-12-23")
            self.assertEqual([r["player"] for r in rows],["Dillon Brooks"]);self.assertEqual([f.name for f in files],["injuries_2026-12-20.csv"])
            self.assertEqual((ex["injury_not_out"],ex["injury_date_mismatch"],ex["injury_report_time_mismatch"]),(1,1,1))
if __name__=="__main__":unittest.main()
