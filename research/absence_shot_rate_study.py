"""U1 conditional shot-rate discovery; only reads local files, stdout JSON."""
from collections import Counter,defaultdict
from pathlib import Path
from datetime import date, datetime
from zoneinfo import ZoneInfo
import argparse,csv,json,math,random,unicodedata

PROSPECTIVE="2026-12-23"
DISCOVERY_END="2026-12-21"
EASTERN=ZoneInfo("America/New_York")
SHOTS=("2pa","3pa","fta")
ARMS=("v1","m2_v1_rate","base_season_conversion","s2","u0","u1")
WEIGHTS={"2pa":2,"3pa":3,"fta":1}
FAMILY="705947d1fed79a1a9f1ae95ec678d0e35882864f55a099b90638ecd0831542ff"
EPOCH="NBA_V1_CLEAN_2026-10-27"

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
def boxes(tr,pr):
    tg=defaultdict(list);pg=defaultdict(list);ex=Counter()
    for r in tr:tg[str(r.get("game_id") or "")].append(r)
    for r in pr:pg[(str(r.get("game_id") or ""),team(r))].append(r)
    pairs=[]
    for gid,ts in sorted(tg.items()):
        if not gid or len(ts)!=2 or {r.get("home_away") for r in ts}!={"home","away"} or len({r.get("game_date") for r in ts})!=1 or not day_ok(ts[0].get("game_date")):ex["invalid_team_pair"]+=1;continue
        sides=[]
        for tr in ts:
            t=team(tr);d=tr["game_date"];tc=shot_counts(tr,True);players={};ids=set();valid=bool(t and tc)
            if not valid:break
            for p in pg[(gid,t)]:
                pid=str(p.get("player_id") or "");name=norm(p.get("player_name"));dn=str(p.get("did_not_play")).casefold();m=num(p.get("minutes"));c=shot_counts(p)
                if not pid or not name or pid in ids or p.get("game_date")!=d or p.get("home_away")!=tr.get("home_away"):
                    valid=False;break
                ids.add(pid)
                if dn=="true":
                    fields=("fg_made","fg_att","threes_made","threes_att","ft_made","ft_att","pts")
                    if m not in (None,0) or any(num(p.get(k)) not in (None,0) for k in fields):valid=False;break
                    continue
                if dn!="false" or m is None or not 0<=m<=65 or c is None or (m==0 and any(c.values())):valid=False;break
                if m>0:players[pid]={"id":pid,"name":name,"label":p["player_name"],"minutes":m,**c}
            if not valid or len(players)<5 or not 235<=sum(p["minutes"] for p in players.values())<=320 or any(sum(p[k] for p in players.values())!=tc[k] for k in tc):break
            sides.append({"team":t,"day":d,"gid":gid,"players":players})
        if len(sides)!=2 or sides[0]["team"]==sides[1]["team"] or set(sides[0]["players"]) & set(sides[1]["players"]):ex["incomplete_or_conflicting_pair"]+=1;continue
        pairs.append(sides)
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

def pair_rates(hist,spells,t,recipient,donor):
    if recipient not in spells or donor not in spells or spells[recipient]["team"]!=t or spells[donor]["team"]!=t:return None
    since=max(spells[recipient]["since"],spells[donor]["since"])
    groups={"with":[],"without":[]}
    for b in hist.get(t,[])[-20:]:
        if b["day"]<since or recipient not in b["players"]:continue
        groups["with" if donor in b["players"] else "without"].append(b["players"][recipient])
    mins={k:sum(p["minutes"] for p in rs) for k,rs in groups.items()}
    if any(len(groups[k])<3 or mins[k]<60 for k in groups):return None
    pool=lambda rs:{k:sum(p[k] for p in rs)/sum(p["minutes"] for p in rs) for k in SHOTS}
    return {"with":pool(groups["with"]),"without":pool(groups["without"]),"all":pool(groups["with"]+groups["without"]),
            "games":{k:len(v) for k,v in groups.items()},"minutes":mins}

def ledger_idx(ledger):
    by=defaultdict(list)
    for r in ledger:
        if r.get("phase")=="ADJUSTED":by[(r.get("date"),norm(r.get("game")))].append(r)
    return by

def ledger_link(s,li):
    rs=li.get((s["date"],norm(s["game"])),[])
    if len(rs)!=1:return None,"missing_or_ambiguous_adjusted_ledger"
    r=rs[0];g,e,tip,lg,rec,lt=map(stamp,(s["generated"],s["execution"],s["tip"],r.get("prediction_generated_at"),r.get("recorded_at_utc"),r.get("tip")))
    if not all((g,e,tip,lg,rec,lt)) or not g==e==lg or not g<=rec<tip or not tip==lt or not e<tip or tip.astimezone(EASTERN).date().isoformat()!=s["date"] or s["prior_cutoff"]!=min(s["date"],g.astimezone(EASTERN).date().isoformat()):return None,"not_synchronized_pretip_ledger"
    h,a=norm(r.get("home")),norm(r.get("away"))
    if not h or not a or h==a or norm(r.get("game"))!=a+h or s["team"] not in (h,a):return None,"ledger_team_mismatch"
    if r.get("injury_feed_healthy") is not True or not isinstance(r.get("home_out"),list) or not isinstance(r.get("away_out"),list):return None,"unhealthy_or_missing_out"
    return r["home_out"] if s["team"]==h else r["away_out"],None

def points(rate,conv,m):
    if num(m) is None or not 0<=m<=48:return None
    val=0.
    for k in SHOTS:
        a,c=num(rate.get(k)),num(conv.get(k))
        if a is None or a<0 or (c is None and a>0) or (c is not None and not 0<=c<=1):return None
        if c is not None:val+=m*a*c*WEIGHTS[k]
    return val

def predict(s,p,paired):
    # Same M2 minutes and prior S2 conversion in all three rate arms.
    r={k:num(s["attempt_rates"].get(k)) for k in SHOTS}
    if None in r.values() or min(r.values())<0:return None
    u0={k:.5*(r[k]+paired["all"][k]) for k in SHOTS};u1={k:.5*(r[k]+paired["without"][k]) for k in SHOTS}
    arms={"s2":r,"u0":u0,"u1":u1};m=num(s["m2_minutes"])
    if m is None:return None
    pr={k:points(v,s["season_conversion"],m) for k,v in arms.items()}
    if None in pr.values() or not math.isclose(pr["s2"],p["m2_season_conversion"],abs_tol=1e-7):return None
    for k in ("v1","m2_v1_rate","base_season_conversion"):
        pr[k]=num(p.get(k))
        if pr[k] is None or pr[k]<0:return None
    return pr,arms

def metrics(rows,arm,actual="actual"):
    errors=[r[arm]-r[actual] for r in rows]
    return {"n":len(errors),"mae":mean(abs(e) for e in errors),"rmse":math.sqrt(mean(e*e for e in errors)) if errors else None,"bias":mean(errors)}
def ci(rows,arm):
    by=defaultdict(list)
    for r in rows:by[r["date"]].append(abs(r["u1"]-r["actual"])-abs(r[arm]-r["actual"]))
    b=[(sum(rs),len(rs)) for _,rs in sorted(by.items())]
    out={"delta":mean(e for rs in by.values() for e in rs),"ci95":None,"dates":len(b)}
    if len(b)>1:
        rng=random.Random(20261222);draws=[]
        for _ in range(2000):
            x=rng.choices(b,k=len(b));draws.append(sum(i[0] for i in x)/sum(i[1] for i in x))
        draws.sort();out["ci95"]=[draws[50],draws[1949]]
    return out

def summarize(rows):
    out={"n":len(rows),"dates":len({r["date"] for r in rows}),"points":{k:metrics(rows,k) for k in ARMS},"paired":{k:ci(rows,k) for k in ARMS if k!="u1"},"rate":{},"attempts":{}}
    for sh in (*SHOTS,"fga"):
        for kind in ("rate","attempts"):
            rs=[]
            for r in rows:
                get=lambda x:x["2pa"]+x["3pa"] if sh=="fga" else x[sh]
                v=get(r["actual_shots"])/(r["actual_minutes"] if kind=="rate" else 1.)
                rs.append({"actual":v,**{k:get(x)*(r["m2_minutes"] if kind=="attempts" else 1.) for k,x in r["rates"].items()}})
            out[kind][sh]={k:metrics(rs,k) for k in ("s2","u0","u1")}
    return out

def validate_report(report,period):
    if report.get("family")!=FAMILY or report.get("epoch")!=EPOCH or report.get("version")!="SHOOT_REB_M2_FIXED_2026_12_21" or report.get("policy")!="READ_ONLY_RESEARCH_NO_LIVE_CHANGES" or report.get("period")!=period:
        raise ValueError("Wrong report identity or source period")
    if period not in ("discovery","prospective") or not day_ok(report.get("start")) or not day_ok(report.get("end")) or report["end"]<report["start"] or (period=="discovery" and report["end"]>DISCOVERY_END) or (period=="prospective" and report["start"]<PROSPECTIVE):
        raise ValueError("Wrong experiment period")

def run(root,reports,period):
    with (root/"data/raw/espn_current_team_box_2026.csv").open(newline="") as f:tr=list(csv.DictReader(f))
    with (root/"data/raw/espn_current_player_box_2026.csv").open(newline="") as f:pr=list(csv.DictReader(f))
    idx,box_ex=boxes(tr,pr)
    li=ledger_idx([json.loads(l) for l in (root/"data/history/nba_game_predictions.jsonl").read_text().splitlines() if l.strip()])
    actual_box={(b["team"],b["gid"]):b for bs in idx.values() for b in bs}
    rows=[];seen=set();ex=Counter();coverage=Counter();cache={};donor_cache={}
    for report in reports:
        validate_report(report,period)
        key=lambda x:(x["date"],x["game_id"],x["player_id"])
        pts={}
        for p in report["rows"]:
            if p["stat"]!="PTS":continue
            k=key(p)
            if k in pts:raise ValueError("Duplicate PTS row")
            pts[k]=p
        ss=set()
        for s in report["shot_rows"]:
            k=key(s)
            if k in seen or k in ss or k not in pts:raise ValueError("Duplicate or unlinked shot row")
            seen.add(k);ss.add(k); p=pts[k]
            if not report["start"]<=s["date"]<=report["end"]:raise ValueError("Row date outside report")
            coverage["pts_source_rows"]+=1
            if any(s.get(f)!=p.get(f) for f in ("game","team","player","prior_cutoff","generated","execution","tip","m2_minutes","actual_minutes")) or p["actual"]!=s["actual_shots"]["pts"]:
                ex["conflicting_report_rows"]+=1;continue
            names,err=ledger_link(s,li)
            if err:ex[err]+=1;continue
            coverage["exact_healthy_ledger"]+=1
            if names:coverage["with_listed_out"]+=1
            cut=s["prior_cutoff"];t=s["team"];pid=s["player_id"]
            if cut not in cache:cache[cut]=prior_context(idx,cut)
            hist,spells=cache[cut]
            dc=(cut,t,tuple(map(str,names)))
            if dc not in donor_cache:donor_cache[dc]=donor_for(hist,spells,t,names)
            donor,err=donor_cache[dc]
            if err:ex[err]+=1;continue
            coverage["principal_resolved"]+=1
            if pid in donor["out_ids"]:ex["recipient_listed_out"]+=1;continue
            if pid not in spells or spells[pid]["name"]!=norm(s["player"]):ex["prior_recipient_identity"]+=1;continue
            pair=pair_rates(hist,spells,t,pid,donor["id"])
            if pair is None:ex["insufficient_with_without_history"]+=1;continue
            coverage["pair_history_eligible"]+=1
            pred=predict(s,p,pair)
            if pred is None:ex["invalid_projection_or_conversion"]+=1;continue
            coverage["valid_candidate"]+=1
            # Only after prediction, use target box to verify outcome and flag contradiction.
            b=actual_box.get((t,str(s["game_id"])));a=b["players"].get(pid) if b and b["day"]==s["date"] else None
            if not a or num(a["minutes"])!=num(s["actual_minutes"]) or any(a[q]!=s["actual_shots"][q] for q in (*SHOTS,"pts","fga")):
                ex["missing_or_conflicting_final_box"]+=1;continue
            predpts,rates=pred
            rows.append({"date":s["date"],"game":s["game"],"player":s["player"],"player_id":pid,"team":t,"donor":donor["label"],"donor_id":donor["id"],"other_listed_out":len(donor["out_ids"])-1,"donor_actual_played":donor["id"] in b["players"],"donor_equiv":donor["expected_shot_equiv"],"role":s.get("role"),"opportunity_up":s.get("opportunity_up"),"pair_history":pair,"actual":p["actual"],"actual_minutes":a["minutes"],"actual_shots":{k:a[k] for k in SHOTS},"m2_minutes":s["m2_minutes"],"rates":rates,**predpts})
        if ss!=set(pts):raise ValueError("Missing shot row for PTS")
    out=summarize(rows);m=out["points"];candidate=m["u1"]
    gains={k:(m[k]["mae"]-candidate["mae"])/m[k]["mae"] if m[k]["mae"] and candidate["mae"] is not None else None for k in ARMS if k!="u1"}
    checks={"prospective":period=="prospective","dates":out["dates"]>=14,"n":len(rows)>=500,"gain":all(v is not None and v>=.01 for v in gains.values()),"ci":all(v["ci95"] is not None and v["ci95"][1]<0 for v in out["paired"].values()),"rmse":bool(rows) and all(candidate["rmse"]<=m[k]["rmse"] for k in ARMS if k!="u1"),"shot_rate":bool(rows) and all(out["rate"][sh]["u1"]["mae"]<=out["rate"][sh][k]["mae"] for sh in ("fga","fta") for k in ("s2","u0"))}
    cohort={"donor_count":len({r["donor_id"] for r in rows}),"team_games":len({(r["date"],r["game"],r["team"]) for r in rows}),"teams":len({r["team"] for r in rows}),"mean_with_games":mean(r["pair_history"]["games"]["with"] for r in rows),"mean_without_games":mean(r["pair_history"]["games"]["without"] for r in rows),"contradictory_actual_donor_played":sum(r["donor_actual_played"] for r in rows)}
    hist_difference={k:mean(r["pair_history"]["without"][k]-r["pair_history"]["with"][k] for r in rows) for k in SHOTS}
    return {"policy":"U1_FROZEN_2026_12_22_RESEARCH_ONLY","period":period,"prospective_from":PROSPECTIVE,"family":FAMILY,"epoch":EPOCH,"source_coverage":dict(coverage),"exclusions":dict(ex),"box_exclusions":box_ex,"cohort":cohort,"historical_mean_without_minus_with_rate":hist_difference,"summary":out,"subgroups":{"starter":summarize([r for r in rows if r["role"]=="STARTER"]),"opportunity_up":summarize([r for r in rows if r["opportunity_up"]]),"donor_actually_played":summarize([r for r in rows if r["donor_actual_played"]])},"review":{"status":"HOLD","gains":gains,"checks":checks,"promotion_authorized":False},"rows":rows}
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--root",type=Path,required=True);p.add_argument("--period",choices=("discovery","prospective"),required=True);p.add_argument("reports",nargs="+",type=Path);a=p.parse_args()
    print(json.dumps(run(a.root,[json.loads(p.read_text()) for p in a.reports],a.period),indent=2,allow_nan=False))
if __name__=="__main__":main()
