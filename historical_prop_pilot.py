"""Manual historical near-tip NBA prop research; never writes live ledgers."""
from __future__ import annotations
import argparse
import json
import math
import os
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import urlencode
from urllib.error import HTTPError
from closing_capture import team, MIN, MAX, MAX_TIP_DIFFERENCE
from game_markets import timestamp
import odds_quota

DATE = "2026-12-14"
BOOKS = ("draftkings", "fanduel", "fanatics")
MARKETS = {"player_points":"PTS","player_rebounds":"REB","player_assists":"AST",
           "player_threes":"THREES","player_points_rebounds_assists":"PRA"}
BASE = "https://api.the-odds-api.com/v4/historical/sports/basketball_nba"
POLICY = "HISTORICAL_ODDS_API_NEAR_TIP_RESEARCH_ONLY"
EPOCH = "NBA_V1_CLEAN_2026-10-27"

def iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def norm(v):
    return " ".join(str(v or "").lower().replace("’", "'").split())

def number(v):
    try:
        x=float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None

def implied(v):
    v=number(v)
    if v is None or abs(v)<100: return None
    return -v/(-v+100) if v<0 else 100/(100+v)

class Halt(Exception): pass

class Client:
    def __init__(self, key, cap, remaining, opener=urlopen):
        self.key, self.cap, self.remaining, self.opener = key, cap, remaining, opener
        self.reserved=0
        self.confirmed=0
        self.requests=[]
    def get(self, path, params, cost):
        if self.reserved+cost>self.cap: raise Halt("CREDIT_CAP")
        if self.remaining is None or self.remaining-cost<odds_quota.reserve():
            raise Halt("QUOTA_RESERVE_OR_UNKNOWN")
        self.reserved+=cost  # conservative: no retry after an uncertain request
        rec={"path":path,"date":params["date"],"max_credits":cost,"charged":None}
        self.requests.append(rec)
        try:
            with self.opener(BASE+path+"?"+urlencode({**params,"apiKey":self.key}), timeout=30) as response:
                remaining=response.headers.get("x-requests-remaining")
                charged=response.headers.get("x-requests-last")
                self.remaining=int(remaining) if remaining is not None else None
                rec["charged"]=int(charged) if charged is not None else None
                if rec["charged"] is not None: self.confirmed+=rec["charged"]
                if rec["charged"] is not None and rec["charged"]>cost:
                    raise Halt("UNEXPECTED_API_COST")
                if self.remaining is None or rec["charged"] is None: raise Halt("MISSING_QUOTA_HEADERS")
                return json.load(response)
        except HTTPError as exc:
            rec["http_status"]=exc.code
            # Only expose structured machine error code and usage headers; never
            # log the request URL, response message, or API key.
            try:
                code=json.loads(exc.read()).get("error_code")
                if isinstance(code,str) and re.fullmatch(r"[A-Z0-9_]{1,80}",code):
                    rec["provider_error_code"]=code
            except Exception: pass
            try:
                self.remaining=int(exc.headers["x-requests-remaining"])
                rec["charged"]=int(exc.headers["x-requests-last"])
                self.confirmed+=rec["charged"]
            except (TypeError, ValueError, KeyError): pass
            raise Halt("HTTP_"+str(exc.code)+("_"+rec["provider_error_code"] if "provider_error_code" in rec else "")) from None
        except Halt: raise
        except Exception as exc:
            raise Halt("UNCERTAIN_REQUEST_"+type(exc).__name__) from None

def identity(event, home, away):
    return team(event.get("home_team"))==home and team(event.get("away_team"))==away

def match_event(events, home, away, tip):
    candidates=[x for x in events if identity(x,home,away) and timestamp(x.get("commence_time"))
                and abs((timestamp(x["commence_time"])-tip).total_seconds())<=MAX_TIP_DIFFERENCE*60
                and x.get("id")]
    return candidates[0] if len(candidates)==1 else None

def snapshot_valid(payload, request, cutoff):
    taken=timestamp(payload.get("timestamp"))
    return taken is not None and taken<=request and MIN <= (cutoff-taken).total_seconds()/60 <= MAX

def quotes(event, taken):
    groups=defaultdict(list)
    for book in event.get("bookmakers",[]):
        if book.get("key") not in BOOKS: continue
        for market in book.get("markets",[]):
            stat=MARKETS.get(market.get("key"))
            update=timestamp(market.get("last_update") or book.get("last_update"))
            if not stat or not update or not 0<=(taken-update).total_seconds()<=1800: continue
            for out in market.get("outcomes",[]):
                player=norm(out.get("description"))
                line=number(out.get("point"))
                side=str(out.get("name","")).upper()
                price=number(out.get("price"))
                if not player or line is None or side not in {"OVER","UNDER"} or implied(price) is None: continue
                groups[(book["key"],player,stat,line)].append((side,price,update))
    paired=defaultdict(list)
    for (book,player,stat,line), pair in groups.items():
        if len(pair)!=2 or {x[0] for x in pair}!={"OVER","UNDER"}: continue
        probs=sum(implied(x[1]) for x in pair)
        for side,price,update in pair:
            paired[(book,player,stat,side)].append({"line":line,"price":price,"no_vig_probability":implied(price)/probs,
                                                   "book_last_update":iso(update)})
    return paired

def compare(entry, pairs, taken):
    key=(entry.get("sportsbook_key"),norm(entry.get("player")),entry.get("stat"),entry.get("side"))
    candidates=pairs.get(key,[])
    generated=timestamp(entry.get("prediction_generated_at_utc"))
    e=number(entry.get("line"))
    base={k:entry.get(k) for k in ("prediction_id","model_family_id","model_artifact_id","evidence_epoch","game","player","stat","side","sportsbook_key","line","odds","market_probability","prediction_generated_at_utc")}
    base["close_matched"]=False
    if not generated or generated>taken: base["reason"]="ENTRY_AFTER_SNAPSHOT_OR_UNKNOWN"
    elif len(candidates)!=1: base["reason"]="MISSING_OR_AMBIGUOUS_EXACT_BOOK_PAIR"
    elif e is None or implied(entry.get("odds")) is None: base["reason"]="INVALID_ENTRY"
    else:
        c=candidates[0]
        lc=(c["line"]-e)*(1 if entry["side"]=="OVER" else -1)
        ep=number(entry.get("market_probability"))
        pc=c["no_vig_probability"]-ep if abs(lc)<1e-9 and ep is not None else None
        beat=lc>0 if abs(lc)>1e-9 else (pc>0.001 if pc is not None else None)
        base.update(close_matched=True, close_line=c["line"],close_odds=c["price"],close_market_probability=c["no_vig_probability"],
                    book_last_update=c["book_last_update"],historical_snapshot_utc=iso(taken),line_clv=round(lc,4),
                    same_line_price_clv_probability=round(pc,6) if pc is not None else None,beat_close=beat)
    return base

def run(root, client):
    pred=json.loads((root/"predictions"/("predictions_"+DATE+".json")).read_text())
    if pred.get("date")!=DATE: raise ValueError("wrong dated schedule")
    games=pred["games"]
    if len(games)!=11: raise ValueError("unexpected pilot slate size")
    entries=defaultdict(list)
    with (root/"data/history/nba_forward_predictions.jsonl").open() as fh:
        for line in fh:
            r=json.loads(line)
            if r.get("date")==DATE and r.get("evidence_epoch")==EPOCH and r.get("market")=="PROP" and r.get("decision")=="BET" and r.get("sportsbook_key") in BOOKS:
                entries[norm(r.get("game"))].append(r)
    report={"slate_date":DATE,"policy":POLICY,"promotion_eligible":False,"forecast_schedule_generated_at":pred.get("generated"),
            "retrieved_at_utc":iso(datetime.now(timezone.utc)),"games":[],"comparisons":[],"halt":None,
            "entry_count":sum(map(len,entries.values()))}
    discoveries={}
    try:
        for g in games:
            tip=timestamp(g["tip"]); home=team(g["home"]["name"]); away=team(g["away"]["name"])
            game=away+" @ "+home
            result={"game":game,"saved_forecast_tip":iso(tip),"status":"PENDING","matched_entries":0}
            report["games"].append(result)
            discover_at=tip-timedelta(minutes=45)
            if discover_at not in discoveries:
                payload=client.get("/events",{"date":iso(discover_at),"dateFormat":"iso"},1)
                taken=timestamp(payload.get("timestamp"))
                if not taken or taken>discover_at or (discover_at-taken).total_seconds()>300:
                    raise Halt("INVALID_DISCOVERY_SNAPSHOT")
                discoveries[discover_at]=payload.get("data",[])
            event=match_event(discoveries[discover_at],home,away,tip)
            if not event: result["status"]="NO_UNIQUE_HISTORICAL_EVENT"; continue
            provider_tip=timestamp(event["commence_time"])
            cutoff=min(tip,provider_tip)
            request=cutoff-timedelta(minutes=18)
            result.update(provider_event_id=event["id"],provider_discovery_tip=iso(provider_tip),requested_snapshot=iso(request))
            payload=client.get("/events/"+event["id"]+"/odds",{"date":iso(request),"dateFormat":"iso","oddsFormat":"american",
                              "bookmakers":",".join(BOOKS),"markets":",".join(MARKETS)},50)
            quote_event=payload.get("data") or {}
            actual_tip=timestamp(quote_event.get("commence_time"))
            if (not actual_tip or not identity(quote_event,home,away) or quote_event.get("id")!=event["id"] or
                abs((actual_tip-tip).total_seconds())>MAX_TIP_DIFFERENCE*60 or not snapshot_valid(payload,request,min(cutoff,actual_tip))):
                result["status"]="INVALID_SNAPSHOT_OR_EVENT"; continue
            taken=timestamp(payload["timestamp"])
            pairs=quotes(quote_event,taken)
            result.update(status="VALID_HISTORICAL_SNAPSHOT" if pairs else "NO_VALID_PAIRS",
                          historical_snapshot_utc=iso(taken),provider_quote_tip=iso(actual_tip),
                          minutes_before_earliest_tip=round((min(cutoff,actual_tip)-taken).total_seconds()/60,3),
                          books=sorted({k[0] for k in pairs}),paired_side_count=sum(map(len,pairs.values())))
            comparisons=[compare(e,pairs,taken) for e in entries.get(norm(game),[])]
            report["comparisons"].extend(comparisons)
            result["matched_entries"]=sum(x["close_matched"] for x in comparisons)
    except Halt as exc:
        report["halt"]=str(exc)
    report["requests"]=client.requests
    matched=[x for x in report["comparisons"] if x["close_matched"]]
    decided=[x for x in matched if x["beat_close"] is not None]
    report["summary"]={"games_planned":len(games),"games_valid":sum(g["status"]=="VALID_HISTORICAL_SNAPSHOT" for g in report["games"]),
                       "entries":report["entry_count"],"matched":len(matched),"beat_close":sum(x["beat_close"] for x in decided),
                       "beat_close_denominator":len(decided),"credits_confirmed":client.confirmed,
                       "credits_reserved_upper_bound":client.reserved,"remaining_last_observed":client.remaining}
    return report

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--max-credits",type=int,default=560)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    if not 1<=a.max_credits<=560: p.error("pilot cap must be 1..560")
    key=os.getenv("ODDS_API_KEY")
    if not key: raise SystemExit("ODDS_API_KEY not available")
    report=run(Path("."),Client(key,a.max_credits,odds_quota.last_remaining()))
    a.out.parent.mkdir(parents=True,exist_ok=True)
    a.out.write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps({"summary":report["summary"],"halt":report["halt"],"game_statuses":[{"game":g["game"],"status":g["status"],"books":g.get("books"),"minutes":g.get("minutes_before_earliest_tip"),"matched":g["matched_entries"]} for g in report["games"]]},indent=2))
    if report["halt"]: raise SystemExit(1)

if __name__=="__main__":
    main()
