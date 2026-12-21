"""Offline discovery audit of archived game totals, 3PM, and raw probabilities.
Never trains, requests odds, writes evidence, or publishes an artifact. Prints JSON.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from minutes_calibration import (actual_stat, adjusted_rows, box_index, game_key,
                                 grade, norm, number, pretip, read_json, stamp, truth)

STATS = ("PTS", "REB", "AST", "THREES", "PRA")
BOOKS = {"draftkings", "fanduel", "fanatics"}
DRAWS = 2000
SEED = 20261221
EASTERN = ZoneInfo("America/New_York")


def csv_rows(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def avg(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def dates(start, end):
    if end < start or (end-start).days > 119:
        raise ValueError("ordered range of at most 120 days required")
    return [(start + timedelta(days=i)).isoformat() for i in range((end-start).days+1)]


def team_name(r):
    return (str(r.get("team_location", "")) + " " + str(r.get("team_name", ""))).strip()


def possessions(r):
    vals = [number(r.get(k)) for k in ("field_goals_attempted", "offensive_rebounds", "turnovers", "free_throws_attempted")]
    if None in vals or min(vals) < 0:
        return None
    fga, oreb, tov, fta = vals
    p = fga - oreb + tov + .44 * fta
    return p if p > 0 else None


def team_game_index(rows):
    by_game = defaultdict(list)
    for r in rows:
        if r.get("game_id") and r.get("game_date"):
            by_game[(r["game_date"], r["game_id"])].append(r)
    pairs, history = {}, defaultdict(list)
    for (day, gid), rs in sorted(by_game.items()):
        if len(rs) != 2 or {r.get("home_away") for r in rs} != {"home", "away"}:
            continue
        home, away = sorted(rs, key=lambda r: r["home_away"], reverse=True)
        hp, ap = possessions(home), possessions(away)
        hs, a_s = number(home.get("points")), number(away.get("points"))
        if None in (hp, ap, hs, a_s) or min(hs, a_s) < 0:
            continue
        h, a = norm(team_name(home)), norm(team_name(away))
        if not h or not a or h == a:
            continue
        key = day, norm(team_name(away) + " @ " + team_name(home))
        if key in pairs:
            raise ValueError("ambiguous team matchup/date")
        pairs[key] = {"home": h, "away": a, "poss": (hp+ap)/2, "home_points": hs, "away_points": a_s}
        history[h].append((day, gid, hp, hs/hp, a_s/hp))
        history[a].append((day, gid, ap, a_s/ap, hs/ap))
    return pairs, history


def prior_cutoff(day, published):
    return min(day, stamp(published).astimezone(EASTERN).date().isoformat())


def prior_team(history, team, day):
    # Same-season archive, strictly earlier Eastern dates. Fixed last 10 games.
    rows = sorted((r for r in history.get(team, []) if r[0] < day), key=lambda r: r[:2])[-10:]
    if len(rows) < 10:
        return None
    return tuple(avg(r[i] for r in rows) for i in (2, 3, 4))


def total_components(pred, p0, e0, p1, actual):
    """Symmetric arithmetic bridge, not model feature attribution or causality."""
    e1 = actual / p1
    pace = (p1-p0)*(e0+e1)/2
    efficiency = (e1-e0)*(p0+p1)/2
    model_gap = p0*e0-pred
    assert math.isclose(pace+efficiency+model_gap, actual-pred, abs_tol=1e-8)
    return {"prior_possessions": p0, "actual_possessions": p1,
            "prior_combined_points_per_possession": e0, "actual_combined_points_per_possession": e1,
            "prior_total_proxy": p0*e0, "pace_component": pace,
            "efficiency_component": efficiency, "proxy_minus_model": model_gap}


def metric_summary(rows, pred="prediction", actual="actual"):
    err = [r[pred]-r[actual] for r in rows]
    return {"n": len(err), "mae": avg(map(abs,err)), "bias": avg(err),
            "rmse": math.sqrt(avg(x*x for x in err)) if err else None}


def total_audit(root, days, team_pair, team_hist):
    ledger = root/"data/history/nba_game_predictions.jsonl"
    archived = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()]
    keys = Counter((r.get("date"), norm(r.get("game")), r.get("phase")) for r in archived)
    rows, excluded = [], Counter()
    for day in days:
        exec_rows = read_json(root/"data/tracking/execution_daily"/f"{day}.json").get("rows", [])
        box_path = root/"data/raw"/f"result_player_box_{day}.csv"
        minutes_by_game = defaultdict(list)
        if box_path.is_file():
            for p in grade(adjusted_rows(exec_rows, day), box_index(csv_rows(box_path), day), day):
                if p["status"] == "MATCHED":
                    minutes_by_game[norm(p["game"])].append(abs(p["error"]))
        for r in archived:
            if r.get("date") != day or r.get("phase") not in {"EARLY", "ADJUSTED"}:
                continue
            key = norm(r["game"])
            if (keys[day,key,r["phase"]] != 1 or not pretip(r.get("recorded_at_utc"),r.get("tip"))
                    or not pretip(r.get("prediction_generated_at"),r.get("tip"))
                    or stamp(r["prediction_generated_at"]) > stamp(r["recorded_at_utc"])):
                excluded["ambiguous_or_posttip_game_forecast"] += 1
                continue
            pair = team_pair.get((day,key))
            if not pair:
                excluded["unmatched_team_box"] += 1
                continue
            actual = pair["home_points"]+pair["away_points"]
            pred, line = number(r.get("pred_total")), number(r.get("market_total"))
            if None in (pred,line):
                excluded["missing_total_forecast_or_line"] += 1
                continue
            cutoff = prior_cutoff(day, r["prediction_generated_at"])
            h, a = prior_team(team_hist, pair["home"], cutoff), prior_team(team_hist, pair["away"], cutoff)
            if h is None or a is None:
                excluded["insufficient_prior_team_games"] += 1
                continue
            # Mean matchup pace; average each offense with opponent defense.
            p0 = (h[0]+a[0])/2
            e0 = (h[1]+a[2]+a[1]+h[2])/2
            v = [number(r.get(k)) for k in ("home_vac_minutes","away_vac_minutes")]
            vac = sum(v) if r.get("injury_feed_healthy") is True and None not in v and min(v)>=0 else None
            errors = minutes_by_game.get(key, [])
            comp = total_components(pred,p0,e0,pair["poss"],actual)
            dominant = max(("pace_component","efficiency_component","proxy_minus_model"),key=lambda k:abs(comp[k]))
            rows.append({"date":day,"phase":r["phase"],"game":r["game"],"prediction":pred,"actual":actual,"line":line,
                         "signed_miss_actual_minus_forecast":actual-pred, **comp,"largest_abs_component":dominant,
                         "archived_vacancy_minutes":vac,"matched_rotation_players":len(errors),
                         "postgame_rotation_mae":avg(errors)})
    def summarize(rs):
        return {"forecast":metric_summary(rs),"line":metric_summary(rs,"line"),
                "prior_proxy":metric_summary(rs,"prior_total_proxy"),
                "mean_abs_components":{k:avg(abs(r[k]) for r in rs) for k in ("pace_component","efficiency_component","proxy_minus_model")},
                "largest_component_counts":dict(Counter(r["largest_abs_component"] for r in rs))}
    early=[r for r in rows if r["phase"]=="EARLY"]
    adjusted=[r for r in rows if r["phase"]=="ADJUSTED"]
    def splits(rs):
        return {"under_30":summarize([r for r in rs if r["archived_vacancy_minutes"] is not None and r["archived_vacancy_minutes"]<30]),
                "30_or_more":summarize([r for r in rs if r["archived_vacancy_minutes"] is not None and r["archived_vacancy_minutes"]>=30]),
                "unknown":summarize([r for r in rs if r["archived_vacancy_minutes"] is None])}
    def worst(rs):
        return sorted(rs,key=lambda r:abs(r["signed_miss_actual_minus_forecast"]),reverse=True)[:10]
    return {"scope":"IMMUTABLE_PRETIP_GAME_PHASE_LEDGER_MATCHED_TO_TEAM_BOX", "excluded":dict(excluded),
            "early":{"summary":summarize(early),"vacancy_splits":splits(early),"largest_misses":worst(early)},
            "adjusted":{"summary":summarize(adjusted),"vacancy_splits":splits(adjusted),"largest_misses":worst(adjusted)},
            "coverage":[{"date":d,"archived_team_box_games":sum(day==d for day,_ in team_pair),
                         "early_graded":sum(r["date"]==d for r in early), "adjusted_graded":sum(r["date"]==d for r in adjusted)} for d in days],
            "rows":rows}



def logloss(p,y):
    p = min(max(p,1e-12),1-1e-12)
    return -math.log(p if y else 1-p)


def probability_summary(rows):
    def score(k):
        return {"brier":avg((r[k]-r["over"])**2 for r in rows),
                "log_loss":avg(logloss(r[k],r["over"]) for r in rows),
                "mean_over_probability":avg(r[k] for r in rows)}
    def bins(k):
        out = []
        for i in range(10):
            sub = [r for r in rows if min(9,int(r[k]*10)) == i]
            if sub:
                out.append({"range":[i/10,(i+1)/10],"n":len(sub),"mean_probability":avg(r[k] for r in sub),"actual_over_rate":avg(r["over"] for r in sub)})
        return out
    return {"n":len(rows),"actual_over_rate":avg(r["over"] for r in rows),"raw":score("raw_over"),
            "market":score("market_over"),"raw_reliability":bins("raw_over"),"market_reliability":bins("market_over"),
            "raw_minus_market_log_loss_ci":block_delta(rows,lambda r: logloss(r["raw_over"],r["over"])-logloss(r["market_over"],r["over"]))}


def block_delta(rows, diff):
    groups = defaultdict(list)
    for r in rows:
        groups[r["date"]].append(diff(r))
    blocks = [(sum(v),len(v)) for _,v in sorted(groups.items())]
    result = {"n":len(rows),"dates":len(blocks),"difference":avg(diff(r) for r in rows),"ci95":None}
    if len(blocks)<2:
        return result
    rng=random.Random(SEED)
    draws=[]
    for _ in range(DRAWS):
        sample=[rng.choice(blocks) for _ in blocks]
        draws.append(sum(x[0] for x in sample)/sum(x[1] for x in sample))
    draws.sort()
    result["ci95"]=[draws[50],draws[1949]]
    return result


def prior_shooting(history, box, day):
    # Same-team player-id, up to 10 prior played games, at least 5/100 min/10 3PA.
    prior = [r for r in history.get(str(box.get("player_id")), []) if r.get("game_date","")<day
             and r.get("team_abbr")==box.get("team_abbr")][-10:]
    if len(prior)<5:
        return None
    fields=[[number(r.get(k)) for r in prior] for k in ("minutes","threes_att","threes_made")]
    if any(x is None or x<0 for v in fields for x in v) or any(m>a for m,a in zip(fields[2],fields[1])):
        return None
    mins, atts, makes = map(sum,fields)
    if mins<100 or atts<10:
        return None
    return atts/mins,makes/atts


def implied_probability(odds):
    return 100/(100+odds) if odds>0 else -odds/(100-odds)


def exact_market_probability(odds, opposite):
    a,b=implied_probability(odds),implied_probability(opposite)
    return a/(a+b)


def prop_rows(root, days, family, epoch, player_hist):
    valid, exclusions = [], Counter()
    for day in days:
        path=root/"data/tracking/execution_daily"/f"{day}.json"
        box_path=root/"data/raw"/f"result_player_box_{day}.csv"
        if not path.is_file() or not box_path.is_file():
            exclusions["missing_date_inputs"]+=1
            continue
        boxes=box_index(csv_rows(box_path),day)
        entries=read_json(path).get("rows",[])
        keys=Counter(r.get("ranking_key") for r in entries if r.get("market")=="PROP")
        for r in entries:
            if r.get("market")!="PROP": continue
            if r.get("date")!=day or r.get("model_family_id")!=family or r.get("evidence_epoch")!=epoch or r.get("capture_class")!="PRETIP_EXECUTION" or not pretip(r.get("execution_generated_at_utc"),r.get("commence_time")):
                exclusions["wrong_family_date_or_timestamp"]+=1; continue
            if not r.get("ranking_key") or keys[r["ranking_key"]]!=1:
                exclusions["ambiguous_key"]+=1; continue
            if r.get("outcome") not in {"WIN","LOSS"}:
                exclusions["nonbinary_or_pending_outcome"]+=1;continue
            stat, side = r.get("stat"),r.get("side")
            if stat not in STATS or side not in {"OVER","UNDER"} or r.get("sportsbook_key") not in BOOKS or r.get("market_source")!="the-odds-api":
                exclusions["unsupported_or_unpriced"]+=1;continue
            pred,line,actual,p,m,odds,opp=[number(r.get(k)) for k in ("projection","line","actual","raw_model_probability","market_probability","odds","opposite_odds")]
            if None in (pred,line,actual,p,m,odds,opp) or not (0<=p<=1 and 0<m<1) or abs(odds)<100 or abs(opp)<100:
                exclusions["invalid_probability_or_quote"]+=1;continue
            if abs(exact_market_probability(odds,opp)-m)>.0001:
                exclusions["market_probability_quote_mismatch"]+=1;continue
            box=boxes.get(game_key(r.get("game"),r.get("player")))
            if not box or truth(box.get("did_not_play")) or (number(box.get("minutes")) or 0)<=0 or actual_stat(box,stat)!=actual or actual==line:
                exclusions["box_mismatch_or_push"]+=1;continue
            over=int(actual>line)
            if (side=="OVER" and over==1 or side=="UNDER" and over==0)!=(r["outcome"]=="WIN"):
                exclusions["outcome_mismatch"]+=1; continue
            out={"date":day,"game":r["game"],"player":r["player"],"stat":stat,"prediction":pred,"actual":actual,"line":line,
                 "over":over,"raw_over":p if side=="OVER" else 1-p,"market_over":m if side=="OVER" else 1-m,
                 "raw_direction_correct":int((pred>line)==bool(over)) if pred!=line else None,
                 "role":r.get("projected_role"),"projected_minutes":number(r.get("projected_minutes")),
                 "actual_minutes":number(box.get("minutes"))}
            if stat=="THREES":
                a=number(box.get("threes_att")); minutes=out["projected_minutes"]
                prior=prior_shooting(player_hist,box,prior_cutoff(day,r["execution_generated_at_utc"]))
                if prior and a is not None and a>=actual>=0 and minutes is not None and minutes>0:
                    a0=minutes*prior[0]; c0=prior[1]; pred0=a0*c0
                    volume=(a-a0)*c0; conversion=actual-a*c0
                    assert math.isclose(volume+conversion+pred0-pred,actual-pred,abs_tol=1e-8)
                    out.update({"prior_attempts":a0,"actual_attempts":a,"prior_conversion":c0,"prior_rate_projection":pred0,
                                "attempt_volume_component":volume,"conversion_component":conversion,"prior_proxy_minus_model":pred0-pred})
            valid.append(out)
    return valid,dict(exclusions)


def three_summary(rows):
    diag=[r for r in rows if "prior_rate_projection" in r]
    directional=[r for r in rows if r["raw_direction_correct"] is not None]
    return {"n":len(rows),"raw_direction_n":len(directional),"raw_direction_rate":avg(r["raw_direction_correct"] for r in directional),
            "v1":metric_summary(rows),"line":metric_summary(rows,"line"),
            "v1_minus_line_mae_ci":block_delta(rows,lambda r:abs(r["prediction"]-r["actual"])-abs(r["line"]-r["actual"])),
            "prior_shooting_diagnostic":{"n":len(diag),"v1":metric_summary(diag),"prior_rate":metric_summary(diag,"prior_rate_projection"),
                "line":metric_summary(diag,"line"),"mean_abs_components":{k:avg(abs(r[k]) for r in diag) for k in ("attempt_volume_component","conversion_component","prior_proxy_minus_model")}}}


def run(root,start,end,family,epoch):
    ds=dates(start,end)
    team_pair,team_hist=team_game_index(csv_rows(root/"data/raw/espn_current_team_box_2026.csv"))
    history=defaultdict(list)
    seen=set()
    for r in sorted(csv_rows(root/"data/raw/espn_current_player_box_2026.csv"),key=lambda r:(r["game_date"],r["game_id"])):
        key=(r["player_id"],r["game_id"])
        if not all(key) or key in seen: raise ValueError("duplicate or missing player identity")
        seen.add(key)
        if (number(r.get("minutes")) or 0)>0 and not truth(r.get("did_not_play")):
            history[r["player_id"]].append(r)
    rows,excluded=prop_rows(root,ds,family,epoch,history)
    threes=[r for r in rows if r["stat"]=="THREES"]
    return {"policy":"READ_ONLY_DISCOVERY_NO_MODEL_CHANGES", "start":ds[0],"end":ds[-1],"family":family,"evidence_epoch":epoch,
            "totals":total_audit(root,ds,team_pair,team_hist),"prop_exclusions":excluded,
            "prop_coverage":[{"date":d,"execution_exists":(root/"data/tracking/execution_daily"/f"{d}.json").is_file(),
                             "result_box_exists":(root/"data/raw"/f"result_player_box_{d}.csv").is_file(),
                             "graded_binary_rows":sum(r["date"]==d for r in rows)} for d in ds],
            "three_pointers":{"overall":three_summary(threes),"by_line":{k:three_summary([r for r in threes if pred(r["line"])]) for k,pred in [("0.5_or_lower",lambda x:x<=.5),("1.5",lambda x:x==1.5),("2.5_or_higher",lambda x:x>=2.5),("other",lambda x:.5<x<2.5 and x!=1.5)]},
               "daily":{d:three_summary([r for r in threes if r["date"]==d]) for d in ds}},
            "calibration":{"overall":probability_summary(rows),"by_stat":{s:probability_summary([r for r in rows if r["stat"]==s]) for s in STATS},
                           "daily":{d:probability_summary([r for r in rows if r["date"]==d]) for d in ds}},
            "limitations":["Exploratory only: no independent prospective confirmation or probability fit.","Execution cohort, not first-observed forward or closing ledger; played, matched binary outcomes only.","Pace uses estimated possessions per game including any overtime; arithmetic components relative to reconstructed prior box-score proxy, not causal model attribution.","Rotation vacancy from archived game-phase ledger; postgame minutes error is hindsight and only for retained players.","Same-game box identity and realized attempts/efficiency are grading or diagnostic values, never predictors; later archive corrections may differ from data available before tip.","Date-block intervals descriptive on small samples."]}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path("."))
    parser.add_argument("--start",type=date.fromisoformat,required=True)
    parser.add_argument("--end",type=date.fromisoformat,required=True)
    parser.add_argument("--family",required=True,help="Explicit archived current prop model family ID")
    parser.add_argument("--epoch",required=True,help="Explicit forward evidence epoch")
    args=parser.parse_args()
    print(json.dumps(run(args.root,args.start,args.end,args.family,args.epoch),indent=2,allow_nan=False))
