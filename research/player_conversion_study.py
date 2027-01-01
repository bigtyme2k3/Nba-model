"""C0/C1/F1 player conversion experiment. Reads local archived research only."""
from collections import Counter,defaultdict
from pathlib import Path
from datetime import datetime,date
from zoneinfo import ZoneInfo
import argparse,csv,json,math,random,unicodedata

FIRST="2026-10-27";DISCOVERY_END="2026-12-21";PROSPECTIVE="2026-12-23"
EAST=ZoneInfo("America/New_York")
FAMILY="705947d1fed79a1a9f1ae95ec678d0e35882864f55a099b90638ecd0831542ff"
EPOCH="NBA_V1_CLEAN_2026-10-27"
SHOT=("2pa","3pa","fta");MADE={"2pa":"2pm","3pa":"3pm","fta":"ftm"}
WEIGHT=dict(zip(SHOT,(2,3,1)))
CONTROLS=("v1","m2_v1_rate","s1","s2","base_s2")
CANDIDATES=("c0","c1","f1");ARMS=CONTROLS+CANDIDATES
PROBS=("recent","season","c0","c1")
def norm(x):return "".join(c for c in unicodedata.normalize("NFKD",str(x or "").casefold()) if c.isalnum()).replace("losangelesclippers","laclippers")
def team(r):return norm(str(r.get("team_location") or "")+" "+str(r.get("team_name") or ""))
def num(x):
    try:
        v=float(x);return v if math.isfinite(v) else None
    except (TypeError,ValueError):return None
def day_ok(d):
    try:return date.fromisoformat(d).isoformat()==d
    except (TypeError,ValueError):return False
def stamp(x):
    try:
        t=datetime.fromisoformat(str(x).replace("Z","+00:00"));return t if t.tzinfo else None
    except (TypeError,ValueError):return None
def mean(x):
    x=list(x);return sum(x)/len(x) if x else None
def shot_counts(r,tm=False):
    fields=("field_goals_made","field_goals_attempted","three_point_field_goals_made","three_point_field_goals_attempted","free_throws_made","free_throws_attempted","points") if tm else ("fg_made","fg_att","threes_made","threes_att","ft_made","ft_att","pts")
    vals=[num(r.get(k)) for k in fields]
    if None in vals or any(v<0 or not v.is_integer() for v in vals):return None
    fg,fga,three,ta,ft,fta,pts=vals
    if not (three<=ta<=fga and 0<=fg-three<=fga-ta and ft<=fta and pts==2*fg+three+ft):return None
    return dict(fga=fga,pts=pts,**{"2pa":fga-ta,"2pm":fg-three,"3pa":ta,"3pm":three,"fta":fta,"ftm":ft})
def index_team(rows):
    by=defaultdict(list);ex=Counter();staged=[]
    for r in rows:
        if not day_ok(r.get("game_date")) or not r.get("game_id"):ex["malformed_key"]+=1;continue
        if r["game_date"]>=FIRST:by[str(r["game_id"])].append(r)
    for gid,rs in sorted(by.items()):
        if len(rs)!=2 or len({r["game_date"] for r in rs})!=1 or {r.get("home_away") for r in rs}!={"home","away"}:ex["bad_pair"]+=1;continue
        sides=[]
        for r in rs:
            c=shot_counts(r,True);o,t,f=[num(r.get(k)) for k in ("offensive_rebounds","turnovers","fouls")]
            if c is None or None in (o,t,f) or min(o,t,f)<0 or any(not x.is_integer() for x in (o,t,f)) or not team(r):break
            poss=c["fga"]-o+t+.44*c["fta"]
            if poss<=0:break
            sides.append({"team":team(r),"day":r["game_date"],"gid":gid,"poss":poss,"fouls":f,"side":r["home_away"],**c})
        if len(sides)!=2 or sides[0]["team"]==sides[1]["team"]:ex["invalid_counts_or_team"]+=1;continue
        h,a=sorted(sides,key=lambda r:r["side"],reverse=True)
        staged.append((h,a))
    n=Counter((r["day"],r["team"]) for pairs in staged for r in pairs)
    valid=[]
    for pair in staged:
        if any(n[r["day"],r["team"]]!=1 for r in pair):ex["ambiguous_team_day"]+=1;continue
        valid.append(pair)
    return sorted(valid,key=lambda p:(p[0]["day"],p[0]["gid"])),dict(ex)

def league_prior(games,cutoff):
    valid=[g for g in games if g[0]["day"]<cutoff];attack=[r for g in valid for r in g]
    if len(valid)<60:return None
    att={k:sum(r[k] for r in attack) for k in SHOT}
    if min(att.values())<=0:return None
    conv={k:sum(r[MADE[k]] for r in attack)/att[k] for k in SHOT}
    if any(not 0<p<1 for p in conv.values()):return None
    poss=sum(r["poss"] for r in attack)
    return {"conv":conv,"fta_per_poss":att["fta"]/poss,"fouls_per_poss":sum(r["fouls"] for r in attack)/poss,"games":len(valid)}
def opponent_prior(games,cutoff,opp,league):
    rows=[]
    for h,a in games:
        if h["day"]>=cutoff:continue
        if h["team"]==opp:rows.append((h,a))
        elif a["team"]==opp:rows.append((a,h))
    if len(rows)<10:return None
    recent=rows[-10:];attacks=[a for _,a in recent]
    allowed={}
    for k in ("2pa","3pa"):
        n=sum(r[k] for r in attacks);m=sum(r[MADE[k]] for r in attacks)
        allowed[k]=(m+200*league["conv"][k])/(n+200)
    fta=(sum(r["fta"] for r in attacks)+500*league["fta_per_poss"])/(sum(r["poss"] for r in attacks)+500)
    fpr=sum(h["fouls"] for h,_ in recent)/sum(h["poss"] for h,_ in recent)
    return {"allowed":allowed,"fta_per_attacking_poss":fta,"fouls_per_own_poss":fpr,"games":10}

def index_players(rows):
    by=defaultdict(list);final={};days=set()
    for r in rows:
        gid,pid=str(r.get("game_id") or ""),str(r.get("player_id") or "")
        if not gid or not pid or not day_ok(r.get("game_date")) or (gid,pid) in final:raise ValueError("invalid or duplicate player game")
        final[gid,pid]=r;m=num(r.get("minutes"))
        if str(r.get("did_not_play")).casefold()=="false" and m is not None and m>0:
            key=(pid,r["game_date"])
            if key in days:raise ValueError("ambiguous player date")
            days.add(key);by[pid].append(r)
    for p in by.values():p.sort(key=lambda r:(r["game_date"],str(r["game_id"])))
    return by,final

def player_prior(history,s):
    earlier=[r for r in history.get(s["player_id"],[]) if r["game_date"]<s["prior_cutoff"]]
    if not earlier or team(earlier[-1])!=s["team"] or norm(earlier[-1].get("player_name"))!=norm(s["player"]):return None
    prior=[r for r in earlier if team(r)==s["team"]]
    if len(prior)!=s["season_games"] or len(prior)<5:return None
    cs=[shot_counts(r) for r in prior]
    if any(c is None for c in cs):return None
    recent=cs[-10:];recent_rows=prior[-10:];m=sum(num(r["minutes"]) for r in recent_rows)
    if not math.isclose(m,s["history_minutes"],abs_tol=1e-8) or len(recent)!=s["history_games"]:return None
    counts={k:(sum(r[MADE[k]] for r in cs),sum(r[k] for r in cs)) for k in SHOT}
    for k,(made,n) in counts.items():
        p=s["season_conversion"].get(k);rn=sum(r[k] for r in recent);rm=sum(r[MADE[k]] for r in recent)
        rp=s["recent_conversion"].get(k);rate=num(s["attempt_rates"].get(k))
        if (n==0 and p is not None) or (n>0 and (num(p) is None or not math.isclose(made/n,p,abs_tol=1e-10))):return None
        if (rn==0 and rp is not None) or (rn>0 and (num(rp) is None or not math.isclose(rm/rn,rp,abs_tol=1e-10))):return None
        if rate is None or not math.isclose(rate,rn/m,abs_tol=1e-10):return None
    return counts

def linked_opponent(s,p):
    if any(s.get(k)!=p.get(k) for k in ("game","team","player","generated","execution","tip","prior_cutoff","m2_minutes","actual_minutes")) or p.get("actual")!=s["actual_shots"]["pts"]:return None
    day=s["date"];g,e,t=map(stamp,(s["generated"],s["execution"],s["tip"]))
    if not all((g,e,t)) or not g<=e<t or t.astimezone(EAST).date().isoformat()!=day or s["prior_cutoff"]!=min(day,g.astimezone(EAST).date().isoformat()):return None
    sides=[norm(x) for x in s["game"].split(" @ ")]
    if len(sides)!=2 or sides[0]==sides[1] or not all(sides) or s["team"] not in sides:return None
    return next(x for x in sides if x!=s["team"])

def validate_report(r,period):
    if r.get("version")!="SHOOT_REB_M2_FIXED_2026_12_21" or r.get("policy")!="READ_ONLY_RESEARCH_NO_LIVE_CHANGES" or r.get("family")!=FAMILY or r.get("epoch")!=EPOCH or r.get("period")!=period:raise ValueError("Invalid source identity")
    if period not in ("discovery","prospective") or not day_ok(r.get("start")) or not day_ok(r.get("end")) or r["end"]<r["start"] or (period=="discovery" and r["end"]>DISCOVERY_END) or (period=="prospective" and r["start"]<PROSPECTIVE):raise ValueError("Invalid period")

def adjust(p,allowed,league):
    if not 0<=p<=1 or not 0<allowed<1 or not 0<league<1:raise ValueError("invalid probability")
    factor=math.sqrt((allowed/(1-allowed))/(league/(1-league)))
    return p*factor/(1-p+p*factor)
def project(rates,conv,minutes):
    pts=0.
    for k in SHOT:
        a,p=rates[k],conv[k]
        if a<0 or (p is None and a>0) or (p is not None and not 0<=p<=1):raise ValueError("invalid shot context")
        pts+=WEIGHT[k]*a*(p if p is not None else 0.)*minutes
    return pts
def predict(s,counts,league,defense):
    m=num(s["m2_minutes"]);base=num(s["base_minutes"])
    if m is None or base is None or not 0<=m<=48 or not 0<=base<=48:return None
    rates={k:num(s["attempt_rates"].get(k)) for k in SHOT}
    if None in rates.values() or min(rates.values())<0:return None
    recent=s["recent_conversion"];season=s["season_conversion"]
    c0={}
    for k,(makes,att) in counts.items():
        pseudo=20 if k=="fta" else 25
        c0[k]=(makes+pseudo*league["conv"][k])/(att+pseudo)
    c1={**c0,**{k:adjust(c0[k],defense["allowed"][k],league["conv"][k]) for k in ("2pa","3pa")}}
    f1={**rates,"fta":rates["fta"]*math.sqrt(defense["fta_per_attacking_poss"]/league["fta_per_poss"])}
    points={"s1":project(rates,recent,m),"s2":project(rates,season,m),"base_s2":project(rates,season,base),"c0":project(rates,c0,m),"c1":project(rates,c1,m),"f1":project(f1,season,m)}
    return points,{"recent":recent,"season":season,"c0":c0,"c1":c1},rates,f1

def metrics(rows,arm,actual="actual"):
    errors=[r[arm]-r[actual] for r in rows];return {"n":len(errors),"mae":mean(abs(e) for e in errors),"rmse":math.sqrt(mean(e*e for e in errors)) if errors else None,"bias":mean(errors)}
def paired(rows,candidate,control):
    by=defaultdict(list)
    for r in rows:by[r["date"]].append(abs(r[candidate]-r["actual"])-abs(r[control]-r["actual"]))
    blocks=[(sum(v),len(v)) for _,v in sorted(by.items())];d={"delta":mean(v for x in by.values() for v in x),"ci95":None,"dates":len(blocks)}
    if len(blocks)>1:
        rng=random.Random(20261222);a=[]
        for _ in range(2000):
            b=rng.choices(blocks,k=len(blocks));a.append(sum(t for t,_ in b)/sum(n for _,n in b))
        a.sort();d["ci95"]=[a[50],a[1949]]
    return d

def shot_scores(rows,types):
    n=0;excluded=0;loss={k:0. for k in PROBS};brier={k:0. for k in PROBS}
    for r in rows:
        for k in types:
            a,m=r["actual_shots"][k],r["actual_shots"][MADE[k]]
            if not a:continue
            if any(r["probs"][v][k] is None for v in PROBS):excluded+=a;continue
            n+=a
            for v in PROBS:
                p=r["probs"][v][k];q=min(max(p,1e-12),1-1e-12)
                loss[v]+=-m*math.log(q)-(a-m)*math.log1p(-q)
                brier[v]+=m*(1-p)**2+(a-m)*p*p
    return {"attempts":n,"excluded_unknown_prior":excluded,"log_loss":{k:v/n if n else None for k,v in loss.items()},"brier":{k:v/n if n else None for k,v in brier.items()}}

def shot_paired_log_loss(rows,types,candidate,control):
    """Descriptive date-block delta in conditional shot log loss; no forecast/gate changes."""
    by=defaultdict(lambda:[0.,0.])
    for r in rows:
        for k in types:
            n,m=r["actual_shots"][k],r["actual_shots"][MADE[k]]
            if not n or any(r["probs"][v][k] is None for v in PROBS):continue
            def loss(v):
                p=min(max(r["probs"][v][k],1e-12),1-1e-12)
                return -m*math.log(p)-(n-m)*math.log1p(-p)
            b=by[r["date"]];b[0]+=loss(candidate)-loss(control);b[1]+=n
    bs=[v for _,v in sorted(by.items())]
    total=sum(x[1] for x in bs)
    d={"attempts":total,"dates":len(bs),"delta":sum(x[0] for x in bs)/total if total else None,"ci95":None}
    if len(bs)>1:
        rng=random.Random(20261222);draw=[]
        for _ in range(2000):
            blocks=rng.choices(bs,k=len(bs));draw.append(sum(x[0] for x in blocks)/sum(x[1] for x in blocks))
        draw.sort();d["ci95"]=[draw[50],draw[1949]]
    return d

def summarize(rows):
    points={k:metrics(rows,k) for k in ARMS}
    logs={k:shot_scores(rows,ts) for k,ts in (("2pa",("2pa",)),("3pa",("3pa",)),("fta",("fta",)),("all",SHOT))}
    fta={}
    for label in ("count","rate"):
        rs=[{"actual":r["actual_shots"]["fta"]/(r["actual_minutes"] if label=="rate" else 1.),"s2":r["rates"]["fta"]*(1 if label=="rate" else r["m2_minutes"]),"f1":r["f1_rates"]["fta"]*(1 if label=="rate" else r["m2_minutes"])} for r in rows]
        fta[label]={k:metrics(rs,k) for k in ("s2","f1")}
    th=[r["threes"] for r in rows if r["threes"] is not None]
    diagnostic_ci={k:{"c0_vs_season":shot_paired_log_loss(rows,ts,"c0","season"),"c1_vs_c0":shot_paired_log_loss(rows,ts,"c1","c0")} for k,ts in (("2pa",("2pa",)),("3pa",("3pa",)),("fta",("fta",)),("all",SHOT))}
    return {"n":len(rows),"dates":len({r["date"] for r in rows}),"points":points,"paired":{a:{k:paired(rows,a,k) for k in CONTROLS+(("c0",) if a=="c1" else ())} for a in CANDIDATES},"conditional_shot_scores":logs,"conditional_shot_logloss_paired":diagnostic_ci,"fta":fta,"threes_subset":{"n":len(th),"dates":len({r["date"] for r in th}),"metrics":{k:metrics(th,k) for k in ("v1","s1","s2","c0","c1")}}}

def gate(s,candidate,period):
    m=s["points"];cm=m[candidate];controls=CONTROLS+(("c0",) if candidate=="c1" else ())
    gains={k:(m[k]["mae"]-cm["mae"])/m[k]["mae"] if m[k]["mae"] and cm["mae"] is not None else None for k in controls}
    l=s["conditional_shot_scores"]
    extra=False
    if s["n"]:
        if candidate=="c0":extra=l["all"]["attempts"]>0 and all(l["all"]["log_loss"]["c0"]<=l["all"]["log_loss"][k] for k in ("recent","season"))
        elif candidate=="c1":extra=all(l[k]["attempts"]>0 and l[k]["log_loss"]["c1"]<=l[k]["log_loss"]["c0"] for k in ("2pa","3pa"))
        else:extra=all(s["fta"][k]["f1"]["mae"]<=s["fta"][k]["s2"]["mae"] for k in ("count","rate"))
    checks={"prospective":period=="prospective","dates":s["dates"]>=14,"n":s["n"]>=500,"gain":all(v is not None and v>=.01 for v in gains.values()),"ci":all(v["ci95"] is not None and v["ci95"][1]<0 for v in s["paired"][candidate].values()),"rmse":s["n"]>0 and all(cm["rmse"]<=m[k]["rmse"] for k in controls),"shot_metric":extra}
    return {"status":"HOLD","checks":checks,"gains":gains,"promotion_authorized":False}

def run(root,reports,period):
    with (root/"data/raw/espn_current_team_box_2026.csv").open(newline="") as f:games,box_ex=index_team(csv.DictReader(f))
    with (root/"data/raw/espn_current_player_box_2026.csv").open(newline="") as f:hist,full=index_players(csv.DictReader(f))
    rows=[];ex=Counter();coverage=Counter();seen=set();league_cache={};def_cache={}
    for report in reports:
        validate_report(report,period)
        key=lambda s:(s["date"],s["game_id"],s["player_id"])
        pt={};th={}
        for r in report["rows"]:
            if r["stat"] not in ("PTS","THREES"):continue
            rmap=pt if r["stat"]=="PTS" else th;k=key(r)
            if k in rmap:raise ValueError("duplicate source stat")
            rmap[k]=r
        local=set()
        for s in report["shot_rows"]:
            k=key(s)
            if k in seen or k not in pt:raise ValueError("duplicate or unmatched shot row")
            seen.add(k);local.add(k);p=pt[k]
            if not report["start"]<=s["date"]<=report["end"]:raise ValueError("row outside source date window")
            coverage["pts_source"]+=1
            opp=linked_opponent(s,p)
            if opp is None:ex["invalid_linkage_or_time"]+=1;continue
            counts=player_prior(hist,s)
            if counts is None:ex["missing_or_conflicting_prior_player"]+=1;continue
            cut=s["prior_cutoff"]
            if cut not in league_cache:league_cache[cut]=league_prior(games,cut)
            lg=league_cache[cut]
            if lg is None:ex["insufficient_prior_league"]+=1;continue
            if (cut,opp) not in def_cache:def_cache[cut,opp]=opponent_prior(games,cut,opp,lg)
            defense=def_cache[cut,opp]
            if defense is None:ex["insufficient_prior_opponent"]+=1;continue
            ans=predict(s,counts,lg,defense)
            if ans is None:ex["invalid_prediction"]+=1;continue
            pred,probs,rates,f1=ans
            if any(not math.isclose(pred[a],p[b],abs_tol=1e-7) for a,b in (("s1","m2_recent"),("s2","m2_season_conversion"),("base_s2","base_season_conversion"))):ex["source_formula_mismatch"]+=1;continue
            pred.update(v1=num(p.get("v1")),m2_v1_rate=num(p.get("m2_v1_rate")))
            if any(v is None or v<0 for v in pred.values()):ex["invalid_v1_control"]+=1;continue
            coverage["valid_forecast"]+=1
            # Final target box is accessed only for grading.
            q=full.get((str(s["game_id"]),str(s["player_id"])))
            act=shot_counts(q) if q else None
            if not q or str(q.get("did_not_play")).casefold()!="false" or not act or q.get("game_date")!=s["date"] or team(q)!=s["team"] or norm(q.get("player_name"))!=norm(s["player"]) or num(q.get("minutes"))!=num(s["actual_minutes"]) or s["actual_minutes"]<=0 or act!=s["actual_shots"]:
                ex["missing_or_mismatched_final_player"]+=1;continue
            tr=th.get(k);thre=None
            if tr is not None:
                if any(tr.get(f)!=p.get(f) for f in ("game","team","player","generated","execution","tip","prior_cutoff","m2_minutes","actual_minutes")) or num(tr["actual"])!=act["3pm"]:
                    ex["three_prop_link_mismatch"]+=1
                else:
                    m=s["m2_minutes"];rr=rates["3pa"];thre={"date":s["date"],"actual":act["3pm"],"v1":tr["v1"],"s1":m*rr*(probs["recent"]["3pa"] or 0),"s2":m*rr*(probs["season"]["3pa"] or 0),"c0":m*rr*probs["c0"]["3pa"],"c1":m*rr*probs["c1"]["3pa"]}
                    if not math.isclose(thre["s1"],tr["m2_recent"],abs_tol=1e-7) or not math.isclose(thre["s2"],tr["m2_season_conversion"],abs_tol=1e-7):ex["three_formula_conflict"]+=1;thre=None
            rows.append({"date":s["date"],"game":s["game"],"team":s["team"],"opponent":opp,"player":s["player"],"player_id":s["player_id"],"game_id":s["game_id"],"actual":act["pts"],"actual_shots":act,"actual_minutes":s["actual_minutes"],"m2_minutes":s["m2_minutes"],"prior_cutoff":cut,"player_season_counts":counts,"league":lg,"opponent_context":defense,"rates":rates,"f1_rates":f1,"probs":probs,"threes":thre,**pred})
        if set(pt)!=local:raise ValueError("PTS coverage mismatches shot report")
    summary=summarize(rows)
    return {"policy":"C0_C1_F1_FROZEN_2026_12_22_RESEARCH_ONLY","period":period,"prospective_from":PROSPECTIVE,"family":FAMILY,"epoch":EPOCH,"coverage":{**coverage,"matched":len(rows),"three_subset":summary["threes_subset"]["n"]},"exclusions":dict(ex),"team_box_exclusions":box_ex,"summary":summary,"review":{a:gate(summary,a,period) for a in CANDIDATES},"rows":rows}
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--root",type=Path,required=True);p.add_argument("--period",choices=("discovery","prospective"),required=True);p.add_argument("reports",nargs="+",type=Path);a=p.parse_args()
    print(json.dumps(run(a.root,[json.loads(p.read_text()) for p in a.reports],a.period),indent=2,allow_nan=False))
if __name__=="__main__":main()
