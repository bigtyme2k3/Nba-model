"""Frozen game-level WOWY study. Read local archives only, no production imports."""
from collections import Counter,defaultdict
from pathlib import Path
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from functools import lru_cache
import argparse,csv,json,math,random,unicodedata,hashlib

STATS=("PTS","AST","REB","THREES")
FAMILY="705947d1fed79a1a9f1ae95ec678d0e35882864f55a099b90638ecd0831542ff"
EPOCH="NBA_V1_CLEAN_2026-10-27"
EASTERN=ZoneInfo("America/New_York")
DISCOVERY_END="2026-12-22"
PROSPECTIVE="2026-12-24"
PLAYER_ARMS=("v1","m2_v1_rate","m2_recent","m2_neutral_recent","m2_raw_without","m2_fixed_half","w1")
TEAM_ARMS=("v1","recent","raw_without","w1")
DEF_ARMS=("recent","raw_without","w1")

def norm(s):
    return "".join(c for c in unicodedata.normalize("NFKD",str(s or "").casefold()) if c.isalnum()).replace("losangelesclippers","laclippers")
def team(r):return norm(str(r.get("team_location") or "")+" "+str(r.get("team_name") or ""))
def num(x):
    try:
        v=float(x);return v if math.isfinite(v) else None
    except (TypeError,ValueError):return None
def stamp(x):
    try:
        t=datetime.fromisoformat(str(x).replace("Z","+00:00"));return t if t.tzinfo else None
    except (TypeError,ValueError):return None
def day_ok(d):
    try:return date.fromisoformat(d).isoformat()==d
    except (TypeError,ValueError):return False
def mean(xs):
    xs=list(xs);return sum(xs)/len(xs) if xs else None
def shot_counts(r,is_team=False):
    fields=("field_goals_made","field_goals_attempted","three_point_field_goals_made","three_point_field_goals_attempted","free_throws_made","free_throws_attempted","points") if is_team else ("fg_made","fg_att","threes_made","threes_att","ft_made","ft_att","pts")
    v=[num(r.get(k)) for k in fields]
    if None in v or any(x<0 or not x.is_integer() for x in v):return None
    fg,fga,tm,ta,ft,fta,pts=v
    if not (tm<=ta<=fga and 0<=fg-tm<=fga-ta and ft<=fta and pts==2*fg+tm+ft):return None
    return dict(fgm=fg,fga=fga,three_made=tm,three_att=ta,ftm=ft,fta=fta,pts=pts,**{"2pa":fga-ta,"3pa":ta})
def boxes(tr,pr,scores):
    tg=defaultdict(list);pg=defaultdict(list);ex=Counter()
    for r in tr:tg[str(r.get("game_id") or "")].append(r)
    for r in pr:pg[(str(r.get("game_id") or ""),team(r))].append(r)
    pairs=[]
    for gid,ts in sorted(tg.items()):
        if not gid or len(ts)!=2 or {r.get("home_away") for r in ts}!={"home","away"} or len({r.get("game_date") for r in ts})!=1 or not day_ok(ts[0].get("game_date")):ex["invalid_team_pair"]+=1;continue
        sides=[]
        for tr in ts:
            t=team(tr);d=tr["game_date"];tc=shot_counts(tr,True);players={};ids=set();valid=bool(t and tc)
            reb,ast,oreb,tov=[num(tr.get(k)) for k in ("rebounds","assists","offensive_rebounds","turnovers")]
            if None in (reb,ast,oreb,tov) or any(x<0 or not x.is_integer() for x in (reb,ast,oreb,tov)):valid=False
            poss=tc["fga"]-oreb+tov+.44*tc["fta"] if valid else 0
            if not 60<=poss<=160:valid=False
            score=scores.get(gid)
            side=tr["home_away"]
            if not score or score["game_date"]!=d or norm(score[side+"_team"])!=t or num(score[side+"_score"])!=(tc or {}).get("pts"):valid=False
            if not valid:break
            for p in pg[(gid,t)]:
                pid=str(p.get("player_id") or "");name=norm(p.get("player_name"));dn=str(p.get("did_not_play")).casefold();m=num(p.get("minutes"));c=shot_counts(p)
                if not pid or not name or pid in ids or p.get("game_date")!=d or p.get("home_away")!=tr.get("home_away"):
                    valid=False;break
                ids.add(pid)
                if dn=="true":
                    fields=("fg_made","fg_att","threes_made","threes_att","ft_made","ft_att","pts","reb","ast")
                    if m not in (None,0) or any(num(p.get(k)) not in (None,0) for k in fields):valid=False;break
                    continue
                if dn!="false" or m is None or not 0<=m<=65 or c is None or (m==0 and any(c.values())):valid=False;break
                ra,aa=num(p.get("reb")),num(p.get("ast"))
                if None in (ra,aa) or any(x<0 or not x.is_integer() for x in (ra,aa)) or (m==0 and (ra or aa)):valid=False;break
                if m>0:players[pid]={"id":pid,"name":name,"label":p["player_name"],"minutes":m,"REB":ra,"AST":aa,"PTS":c["pts"],"THREES":c["three_made"],**c}
            if not valid or len(players)<5 or not 235<=sum(p["minutes"] for p in players.values())<=320 or any(sum(p[k] for p in players.values())!=tc[k] for k in tc):break
            if sum(p["AST"] for p in players.values())!=ast:break
            sides.append({"team":t,"day":d,"gid":gid,"players":players,"poss":poss,"counts":{k:sum(p[k] for p in players.values()) for k in STATS}})
        if len(sides)!=2 or sides[0]["team"]==sides[1]["team"] or set(sides[0]["players"]) & set(sides[1]["players"]):ex["incomplete_or_conflicting_pair"]+=1;continue
        for i,b in enumerate(sides):
            opp=sides[1-i];b.update(opp=opp["team"],allowed=opp["counts"],defposs=opp["poss"])
        if sides[0]["day"]>="2026-10-27":pairs.append(sides)
    n=Counter((b["day"],b["team"]) for g in pairs for b in g)
    idx=defaultdict(list)
    for sides in pairs:
        if any(n[b["day"],b["team"]]!=1 for b in sides):ex["ambiguous_team_day"]+=1;continue
        for b in sides:idx[b["team"]].append(b)
    for ts in idx.values():ts.sort(key=lambda b:(b["day"],b["gid"]))
    return dict(idx),dict(ex)

def prior_context(idx,cutoff):
    hist={t:[b for b in bs if b["day"]<cutoff] for t,bs in idx.items()}
    appearances=defaultdict(list)
    for t,bs in hist.items():
        for b in bs:
            for i,p in b["players"].items():appearances[i].append((b["day"],t,p))
    spells={}
    for i,rs in appearances.items():
        rs.sort(key=lambda r:r[0])
        if len({d for d,_,_ in rs})!=len(rs):continue
        last=rs[-1][1];since=rs[-1][0]
        for d,t,p in reversed(rs):
            if t!=last:break
            since=d
        spells[i]={"team":last,"since":since,"name":rs[-1][2]["name"],"label":rs[-1][2]["label"]}
    return hist,spells

def donor_for(hist,spells,t,names):
    if not isinstance(names,list) or any(not isinstance(n,str) or not norm(n) for n in names) or len({norm(n) for n in names})!=len(names):return None,"invalid_out_list"
    if not names:return None,"no_listed_out"
    earlier=hist.get(t,[])
    if len(earlier)<10:return None,"insufficient_team_history"
    ids=[]
    for n in names:
        matches=[i for i,p in spells.items() if p["team"]==t and p["name"]==norm(n)]
        if len(matches)!=1:return None,"unresolved_or_ambiguous_out"
        ids.append(matches[0])
    vals=[]
    for i in ids:
        ten=earlier[-10:]
        # Denominator is team games (nonappearance=zero); no pre-spell donation.
        eq=sum((b["players"][i]["fga"]+.44*b["players"][i]["fta"]) for b in ten if i in b["players"] and b["day"]>=spells[i]["since"])/10
        vals.append((eq,i))
    eq,i=sorted(vals,key=lambda v:(-v[0],v[1]))[0]
    if eq<5:return None,"principal_below_5_shot_equiv"
    return {"id":i,"label":spells[i]["label"],"expected_shot_equiv":eq,"out_ids":ids},None

def csvrows(p):
    with p.open(newline="") as f:return list(csv.DictReader(f))

def final_scores(rows):
    by=defaultdict(list)
    for r in rows:
        if str(r.get("is_final")).lower()=="true" and r.get("status")=="STATUS_FINAL" and all(num(r.get(k)) is not None and num(r[k])>0 for k in ("home_score","away_score")):
            by[str(r["game_id"])].append(r)
    return {k:v[0] for k,v in by.items() if len(v)==1}

def game_key(g,p):
    sides=str(g or "").split(" @ ")
    return (norm(g),norm(p)) if len(sides)==2 and all(norm(s) for s in sides) else ("","")

def latest_snapshots(rows,day):
    groups=defaultdict(list);ex=Counter()
    for r in rows:
        if r.get("date")!=day or r.get("market")!="PROP":continue
        g,e,t=[stamp(r.get(k)) for k in ("prediction_generated_at_utc","execution_generated_at_utc","commence_time")]
        key=game_key(r.get("game"),r.get("player"))
        if not all(key) or not all((g,e,t)) or not g<=e<t or t.astimezone(EASTERN).date().isoformat()!=day:ex["bad_prop_timestamp_identity"]+=1;continue
        groups[key].append((e,g,t,r))
    out={}
    for key,rs in groups.items():
        newest=max(x[0] for x in rs);rs=[x for x in rs if x[0]==newest];rr=[x[3] for x in rs]
        if {r.get("model_family_id") for r in rr}!={FAMILY} or {r.get("evidence_epoch") for r in rr}!={EPOCH}:ex["family_epoch"]+=1;continue
        if len({(x[1],x[2],x[3].get("model_artifact_id")) for x in rs})!=1 or not rr[0].get("model_artifact_id"):ex["conflicting_prop_identity"]+=1;continue
        _,g,t,r=rs[0]
        b={num(x.get("base_projected_minutes")) for x in rr};m={num(x.get("projected_minutes")) for x in rr}
        if len(b)!=1 or len(m)!=1 or None in b|m or not 0<=next(iter(b))<=48 or not 0<next(iter(m))<=48:ex["invalid_minutes"]+=1;continue
        base,adj=next(iter(b)),next(iter(m))
        stats={}
        for k in STATS:
            v={num(x.get("projection")) for x in rr if str(x.get("stat")).upper()==k}
            if len(v)==1 and None not in v and next(iter(v))>=0:stats[k]=next(iter(v))
            else:ex["missing_conflicting_"+k]+=1
        if stats:out[key]={"game":r["game"],"player":r["player"],"generated":g,"execution":newest,"tip":t,"cutoff":min(day,g.astimezone(EASTERN).date().isoformat()),"base":base,"adjusted":adj,"m2":base+.25*(adj-base),"stats":stats}
    return out,ex,len(groups)

def healthy_ledger(r):
    g,rec,t=map(stamp,(r.get("prediction_generated_at"),r.get("recorded_at_utc"),r.get("tip")))
    h,a=norm(r.get("home")),norm(r.get("away"))
    if not all((g,rec,t,h,a)) or h==a or norm(r.get("game"))!=a+h or not g<=rec<t or t.astimezone(EASTERN).date().isoformat()!=r.get("date"):return None
    if r.get("injury_feed_healthy") is not True or any(not isinstance(r.get(k),list) or any(not isinstance(n,str) or not norm(n) for n in r[k]) or len({norm(n) for n in r[k]})!=len(r[k]) for k in ("home_out","away_out")):return None
    return {"g":g,"tip":t,"cutoff":min(r["date"],g.astimezone(EASTERN).date().isoformat()),"home":h,"away":a,"outs":{h:r["home_out"],a:r["away_out"]}}

def shrink(recent,without,exposure,prior):
    if exposure<=0 or prior<=0:raise ValueError("positive exposures required")
    w=exposure/(exposure+prior)
    return (1-w)*recent+w*without,w

class Study:
    def __init__(self,idx):self.idx=idx
    @lru_cache(None)
    def context(self,cutoff):return prior_context(self.idx,cutoff)
    @lru_cache(None)
    def factor(self,t,cut,k,direction):
        # Allowed counts / opposing possession; own offense / own possession.
        if direction not in ("def","off"):raise ValueError("bad direction")
        hist,_=self.context(cut)
        league=[b for bs in hist.values() for b in bs]
        if len(league)<120:return None # 60 paired league games
        cnt,exp,prior=("allowed","defposs",850) if direction=="def" else ("counts","poss",550)
        league_rate=sum(b[cnt][k] for b in league)/sum(b[exp] for b in league)
        recent=hist.get(t,[])[-10:]
        if len(recent)<5 or league_rate<=0:return None
        return (sum(b[cnt][k] for b in recent)+prior*league_rate)/(sum(b[exp] for b in recent)+prior)/league_rate

    def player(self,s,t,pid,donor,k):
        hist,spells=self.context(s["cutoff"])
        if pid not in spells or spells[pid]["team"]!=t:return None
        since=max(spells[pid]["since"],spells[donor]["since"])
        recent=[b for b in hist[t] if b["day"]>=spells[pid]["since"] and pid in b["players"]][-10:]
        groups={label:[] for label in ("with","without")}
        for b in hist[t][-20:]:
            if b["day"]>=since and pid in b["players"]:
                groups["with" if donor in b["players"] else "without"].append(b)
        def pool(bs,n,m):
            if len(bs)<n or sum(b["players"][pid]["minutes"] for b in bs)<m:return None
            factors=[self.factor(b["opp"],b["day"],k,"def") for b in bs]
            if any(f is None or f<=0 for f in factors):return None
            mins=sum(b["players"][pid]["minutes"] for b in bs)
            count=sum(b["players"][pid][k] for b in bs)
            return {"games":len(bs),"minutes":mins,"rate":count/mins,"neutral":count/sum(b["players"][pid]["minutes"]*f for b,f in zip(bs,factors))}
        r=pool(recent,5,100);w=pool(groups["with"],3,60);wo=pool(groups["without"],3,60)
        if not all((r,w,wo)):return None
        factor=self.factor(s["opp"],s["cutoff"],k,"def")
        if factor is None:return None
        rate,weight=shrink(r["neutral"],wo["neutral"],wo["minutes"],200);m=s["m2"];v=s["stats"][k]
        return {"v1":v,"m2_v1_rate":v*m/s["adjusted"],"m2_recent":m*r["rate"],"m2_neutral_recent":m*factor*r["neutral"],"m2_raw_without":m*factor*wo["neutral"],"m2_fixed_half":m*factor*(r["neutral"]+wo["neutral"])/2,"w1":m*factor*rate,"with":w,"without":wo,"recent":r,"weight":weight,"target_factor":factor}

    def team_rates(self,t,opp,cut,donor,direction):
        hist,spells=self.context(cut)
        recent=hist.get(t,[])[-10:];other=hist.get(opp,[])[-10:]
        if len(recent)<10 or len(other)<10:return None
        cnt,exp,prior,od=("counts","poss",550,"def") if direction=="off" else ("allowed","defposs",850,"off")
        groups={"with":[],"without":[]}
        for b in hist[t][-20:]:
            if b["day"]>=spells[donor]["since"]:groups["with" if donor in b["players"] else "without"].append(b)
        def pool(bs,min_g,min_p):
            poss=sum(b[exp] for b in bs)
            if len(bs)<min_g or poss<min_p:return None
            factors=[self.factor(b["opp"],b["day"],"PTS",od) for b in bs]
            if any(f is None or f<=0 for f in factors):return None
            return {"games":len(bs),"possessions":poss,"neutral":sum(b[cnt]["PTS"] for b in bs)/sum(b[exp]*f for b,f in zip(bs,factors))}
        r=pool(recent,10,200);w=pool(groups["with"],3,200);wo=pool(groups["without"],3,200)
        factor=self.factor(opp,cut,"PTS",od)
        if not all((r,w,wo,factor)):return None
        rate,weight=shrink(r["neutral"],wo["neutral"],wo["possessions"],prior)
        pace=(mean(b["poss"] for b in recent)+mean(b["poss"] for b in other))/2
        return {"recent_rate":factor*r["neutral"],"raw_without_rate":factor*wo["neutral"],"w1_rate":factor*rate,"with":w,"without":wo,"recent_pool":r,"weight":weight,"target_factor":factor,"pace":pace}

def metrics(rows,arm):
    e=[r[arm]-r["actual"] for r in rows]
    return {"n":len(e),"mae":mean(abs(x) for x in e),"rmse":math.sqrt(mean(x*x for x in e)) if e else None,"bias":mean(e)}
def paired(rows,control):
    by=defaultdict(list)
    for r in rows:by[r["date"]].append(abs(r["w1"]-r["actual"])-abs(r[control]-r["actual"]))
    blocks=[(sum(v),len(v)) for _,v in sorted(by.items())];ci=None
    if len(blocks)>1:
        rng=random.Random(20261223);draw=[]
        for _ in range(2000):
            b=rng.choices(blocks,k=len(blocks));draw.append(sum(x[0] for x in b)/sum(x[1] for x in b))
        draw.sort();ci=[draw[50],draw[1949]]
    return {"delta":mean(x for v in by.values() for x in v),"ci95":ci}
def summary(rows,arms,period,min_dates,min_rows):
    m={k:metrics(rows,k) for k in arms};p={k:paired(rows,k) for k in arms if k!="w1"}
    gains={k:(m[k]["mae"]-m["w1"]["mae"])/m[k]["mae"] if m[k]["mae"] and m["w1"]["mae"] is not None else None for k in p}
    dates=len({r["date"] for r in rows})
    checks={"prospective":period=="prospective","dates":dates>=min_dates,"rows":len(rows)>=min_rows,"gain":all(v is not None and v>=.01 for v in gains.values()),"ci":all(v["ci95"] is not None and v["ci95"][1]<0 for v in p.values()),"rmse":bool(rows) and all(m["w1"]["rmse"]<=m[k]["rmse"] for k in p)}
    return {"n":len(rows),"dates":dates,"metrics":m,"paired":p,"gain":gains,"checks":checks,"decision":"REVIEW_REQUIRED" if all(checks.values()) else "HOLD","mean_weight":mean(r["weight"] for r in rows)}
def calendar(start,end,period):
    a,b=date.fromisoformat(start),date.fromisoformat(end)
    if a.isoformat()!=start or b.isoformat()!=end or b<a or (b-a).days>119 or period not in ("discovery","prospective") or (period=="discovery" and end>DISCOVERY_END) or (period=="prospective" and start<PROSPECTIVE):raise ValueError("invalid period")
    return [(a+timedelta(days=i)).isoformat() for i in range((b-a).days+1)]

def run(root,scorefile,start,end,period):
    days=calendar(start,end,period);raw=root/"data/raw";files={}
    def record(p):
        files[str(p.relative_to(root)) if p.is_relative_to(root) else str(p)]=hashlib.sha256(p.read_bytes()).hexdigest()
        return p
    idx,bex=boxes(csvrows(record(raw/"espn_current_team_box_2026.csv")),csvrows(record(raw/"espn_current_player_box_2026.csv")),final_scores(csvrows(record(scorefile))))
    study=Study(idx);actual={(b["day"],t,b["opp"]):b for t,bs in idx.items() for b in bs}
    ledger=defaultdict(list)
    for l in record(root/"data/history/nba_game_predictions.jsonl").read_text().splitlines():
        if l.strip():
            r=json.loads(l)
            if r.get("phase")=="ADJUSTED" and r.get("date") in days:ledger[(r["date"],norm(r.get("game")))].append(r)
    rows=[];teams=[];defs=[];daylog=[];coverage=Counter()
    for day in days:
        ex=Counter();valid={};donors={};daycov=Counter()
        for (d,g),rs in sorted(ledger.items()):
            if d!=day:continue
            if len(rs)!=1 or (h:=healthy_ledger(rs[0])) is None:ex["unhealthy_ambiguous_adjusted_game"]+=1;continue
            r=rs[0];valid[g]=(r,h);hist,spells=study.context(h["cutoff"])
            for t,opp,side in ((h["home"],h["away"],1),(h["away"],h["home"],-1)):
                dor,err=donor_for(hist,spells,t,h["outs"][t])
                if err:ex["team_"+err]+=1;continue
                donors[g,t]=dor;daycov["team_principal_resolved"]+=1
                off=study.team_rates(t,opp,h["cutoff"],dor["id"],"off")
                de=study.team_rates(t,opp,h["cutoff"],dor["id"],"def")
                total,margin=num(r.get("pred_total")),num(r.get("pred_home_margin"))
                if off is None or de is None or total is None or margin is None or total<=abs(margin):ex["team_insufficient_history_or_prediction"]+=1;continue
                v1=(total+side*margin)/2
                # Target box is accessed only after building both forecasts.
                af={k:.5*(v1+off[k+"_rate"]*off["pace"]) for k in ("recent","raw_without","w1")}
                df={k:100*de[k+"_rate"] for k in ("recent","raw_without","w1")}
                b=actual.get((day,t,opp))
                if b is None:ex["missing_team_final"]+=1;continue
                common={"date":day,"game":r["game"],"team":t,"donor":dor["label"],"donor_actual_played":dor["id"] in b["players"],"prior_cutoff":h["cutoff"],"game_id":b["gid"]}
                teams.append({**common,"actual":b["counts"]["PTS"],"v1":v1,**af,"details":off,"weight":off["weight"]})
                defs.append({**common,"actual":100*b["allowed"]["PTS"]/b["defposs"],**df,"details":de,"weight":de["weight"]})
        ep=root/"data/tracking/execution_daily"/(day+".json");bp=raw/("result_player_box_"+day+".csv")
        if ep.exists() and bp.exists():
            snapshots,sx,n=latest_snapshots(json.loads(record(ep).read_text())["rows"],day);ex.update(sx);daycov["player_snapshots_seen"]=n;daycov["valid_snapshot"]=len(snapshots)
            dated=defaultdict(list)
            for p in csvrows(record(bp)):dated[(str(p["game_id"]),str(p["player_id"]))].append(p)
            for (game,name),s in sorted(snapshots.items()):
                item=valid.get(game)
                if not item:ex["missing_healthy_ledger"]+=1;continue
                r,h=item
                if not s["generated"]==s["execution"]==h["g"] or s["tip"]!=h["tip"] or s["cutoff"]!=h["cutoff"]:ex["not_exact_synchronized"]+=1;continue
                daycov["synchronized"]+=1
                hist,spells=study.context(s["cutoff"])
                possible=[i for i,p in spells.items() if p["name"]==name and p["team"] in h["outs"]]
                if len(possible)!=1:ex["prior_recipient_identity"]+=1;continue
                pid=possible[0];t=spells[pid]["team"];opp=h["away"] if t==h["home"] else h["home"]
                if h["outs"][t]:daycov["player_listed_out_context"]+=1
                dor=donors.get((game,t))
                if not dor or pid in dor["out_ids"]:ex["no_principal_or_recipient_out"]+=1;continue
                daycov["player_principal_resolved"]+=1
                s["opp"]=opp
                for k in s["stats"]:
                    pred=study.player(s,t,pid,dor["id"],k)
                    if pred is None:ex["insufficient_player_history_"+k]+=1;continue
                    daycov["player_eligible_"+k]+=1
                    b=actual.get((day,t,opp));p=b["players"].get(pid) if b else None
                    ds=dated.get((b["gid"],pid),[]) if b else []
                    field={"PTS":"pts","AST":"ast","REB":"reb","THREES":"threes_made"}[k]
                    if not p or len(ds)!=1:ex["missing_final_player"]+=1;continue
                    dr=ds[0]
                    if dr.get("game_date")!=day or team(dr)!=t or norm(dr.get("player_name"))!=name or str(dr.get("did_not_play")).lower()!="false" or num(dr.get("minutes"))!=p["minutes"] or num(dr.get(field))!=p[k] or shot_counts(dr)!={z:p[z] for z in ("fgm","fga","three_made","three_att","ftm","fta","pts","2pa","3pa")}:ex["conflicting_final_player"]+=1;continue
                    rows.append({"date":day,"game":r["game"],"team":t,"player":s["player"],"player_id":pid,"game_id":b["gid"],"donor":dor["label"],"donor_actual_played":dor["id"] in b["players"],"stat":k,"actual":p[k],"actual_minutes":p["minutes"],"m2_minutes":s["m2"],"prior_cutoff":s["cutoff"],**pred})
        else:ex["missing_dated_execution_or_result"]+=1
        coverage.update(daycov);daylog.append({"date":day,"coverage":dict(daycov),"exclusions":dict(ex),"players_graded":dict(Counter(r["stat"] for r in rows if r["date"]==day)),"team_sides_graded":sum(r["date"]==day for r in teams)})
    return {"version":"W1_GAME_LEVEL_2026_12_23","policy":"READ_ONLY_RESEARCH_NO_LIVE_CHANGES","period":period,"start":start,"end":end,"prospective_from":PROSPECTIVE,"family":FAMILY,"epoch":EPOCH,"box_exclusions":bex,"valid_team_games":sum(map(len,idx.values())),"coverage":dict(coverage),"days":daylog,"player":{k:summary([r for r in rows if r["stat"]==k],PLAYER_ARMS,period,14,500) for k in STATS},"team_points":summary(teams,TEAM_ARMS,period,21,150),"defensive_pp100":summary(defs,DEF_ARMS,period,21,150),"rows":rows,"team_rows":teams,"defensive_rows":defs,"input_sha256":files}
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--root",type=Path,default=Path("."));p.add_argument("--scores",type=Path);p.add_argument("--start",required=True);p.add_argument("--end",required=True);p.add_argument("--period",choices=("discovery","prospective"),required=True)
    a=p.parse_args();print(json.dumps(run(a.root,a.scores or a.root/"data/raw/scores.csv",a.start,a.end,a.period),indent=2,sort_keys=True,allow_nan=False))
if __name__=="__main__":main()
