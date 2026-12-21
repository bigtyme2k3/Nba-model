"""E1 fixed factorized efficiency experiment. Offline stdout-only; no model fitting."""
from __future__ import annotations

import argparse
import csv
import json
import math
from itertools import combinations
import random
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from minutes_calibration import norm, number, stamp

VERSION = "E1_FIXED_2026_12_21"
E2_VERSION = "E2_SEASON_CONVERSION_FIXED_2026_12_21"
PROSPECTIVE_FROM = "2026-12-22"
WINDOW = 10
LEAGUE_MIN_GAMES = 60
SHRINK = .75
BLEND = .5
MIN_DATES, MIN_GAMES, MIN_COVERAGE, MIN_GAIN = 21, 150, .90, .01
DRAWS, SEED = 2000, 20261221
EASTERN = ZoneInfo("America/New_York")
PHASES = ("EARLY", "ADJUSTED")
FIELDS = {"fgm":"field_goals_made", "fga":"field_goals_attempted",
          "3pm":"three_point_field_goals_made", "3pa":"three_point_field_goals_attempted",
          "ftm":"free_throws_made", "fta":"free_throws_attempted",
          "oreb":"offensive_rebounds", "tov":"turnovers", "pts":"points"}
PROBS = {"two_pct", "three_pct", "three_share", "ft_pct"}
CONTROLS = ("v1", "midpoint_blend", "direct_blend")
PREDICTIONS = (*CONTROLS, "factor_blend", "midpoint_total", "direct_total", "factor_total")
E2_CONTROLS = (*CONTROLS,"factor_blend")
BRIDGE_GROUPS = {
    "two_point_conversion": ("two_pct",),
    "three_point_conversion": ("three_pct",),
    "three_point_share": ("three_share",),
    "free_throws": ("ft_rate", "ft_pct"),
    "turnovers_and_offensive_rebounds": ("tov_rate", "oreb_rate"),
}


def mean(values):
    values = list(values)
    return sum(values)/len(values) if values else None


def iso_day(value):
    try:
        return date.fromisoformat(str(value)).isoformat() == value
    except (ValueError, TypeError):
        return False


def day_range(start, end, period):
    if not iso_day(start) or not iso_day(end) or end < start:
        raise ValueError("ordered ISO calendar dates required")
    if period == "prospective" and start < PROSPECTIVE_FROM:
        raise ValueError("prospective dates begin December 22, 2026")
    if period == "discovery" and end >= PROSPECTIVE_FROM:
        raise ValueError("discovery cannot include prospective dates")
    lo, hi = date.fromisoformat(start), date.fromisoformat(end)
    if (hi-lo).days > 366:
        raise ValueError("range exceeds 367 days")
    return [(lo+timedelta(days=i)).isoformat() for i in range((hi-lo).days+1)]


def box_counts(row):
    c = {k:number(row.get(field)) for k,field in FIELDS.items()}
    if any(v is None or v < 0 or not v.is_integer() for v in c.values()):
        return None
    if not (0 < c["fga"] and 0 <= c["3pm"] <= c["3pa"] <= c["fga"]
            and 0 <= c["fgm"]-c["3pm"] <= c["fga"]-c["3pa"]
            and c["ftm"] <= c["fta"] and c["pts"] == 2*c["fgm"]+c["3pm"]+c["ftm"]):
        return None
    c["poss"] = c["fga"]-c["oreb"]+c["tov"]+.44*c["fta"]
    if c["poss"] <= 0:
        return None
    return c


@dataclass(frozen=True)
class Box:
    day: str
    gid: str
    team: str
    counts: dict


@dataclass(frozen=True)
class Pair:
    home: Box
    away: Box

    @property
    def day(self):
        return self.home.day


def name(row):
    return norm(str(row.get("team_location") or "")+" "+str(row.get("team_name") or ""))


def paired_boxes(rows):
    groups = defaultdict(list)
    invalid = Counter()
    for r in rows:
        if not r.get("game_id") or not iso_day(r.get("game_date")):
            invalid["invalid_box_key_rows"] += 1
            continue
        groups[str(r["game_id"])].append(r)
    staged = []
    for gid, rs in sorted(groups.items()):
        if (len(rs) != 2 or {r.get("home_away") for r in rs} != {"home","away"}
                or len({r["game_date"] for r in rs}) != 1):
            invalid["incomplete_or_duplicate_box_game"] += 1
            continue
        h, a = sorted(rs, key=lambda r:r["home_away"], reverse=True)
        hc, ac = box_counts(h), box_counts(a)
        if not name(h) or not name(a) or name(h)==name(a) or hc is None or ac is None:
            invalid["invalid_box_counts_or_teams"] += 1
            continue
        staged.append(Pair(Box(h["game_date"],gid,name(h),hc), Box(a["game_date"],gid,name(a),ac)))
    # Exclude all conflicting team/day games rather than selecting an arbitrary row.
    n = Counter((p.day,b.team) for p in staged for b in (p.home,p.away))
    pairs = {}
    for p in staged:
        if any(n[p.day,b.team] != 1 for b in (p.home,p.away)):
            invalid["ambiguous_team_date_game"] += 1
            continue
        pairs[p.day,p.home.team,p.away.team] = p
    return pairs, invalid


def pooled(boxes):
    c = {k:sum(b.counts[k] for b in boxes) for k in (*FIELDS,"poss")}
    two_a, two_m = c["fga"]-c["3pa"], c["fgm"]-c["3pm"]
    if min(two_a,c["3pa"],c["fta"],c["fga"],c["poss"]) <= 0:
        return None
    return {"two_pct":two_m/two_a, "three_pct":c["3pm"]/c["3pa"],
            "three_share":c["3pa"]/c["fga"], "ft_rate":c["fta"]/c["fga"],
            "ft_pct":c["ftm"]/c["fta"], "tov_rate":c["tov"]/c["poss"],
            "oreb_rate":c["oreb"]/c["poss"], "ppp":c["pts"]/c["poss"],
            "pace":c["poss"]/len(boxes)}


def prior_context(pairs, cutoff, home, away):
    league = [p for p in pairs.values() if p.day < cutoff]
    if len(league) < LEAGUE_MIN_GAMES:
        return None
    l = pooled([b for p in league for b in (p.home,p.away)])
    context = {}
    for team in (home,away):
        games = sorted((p for p in league if team in (p.home.team,p.away.team)),
                       key=lambda p:(p.day,p.home.gid))[-WINDOW:]
        if len(games) < WINDOW:
            return None
        own, allowed = [], []
        for p in games:
            b, o = (p.home,p.away) if p.home.team==team else (p.away,p.home)
            own.append(b); allowed.append(o)
        context[team] = (pooled(own),pooled(allowed))
    if l is None or any(v is None for vs in context.values() for v in vs):
        return None
    return l, context


def matchup(off, allowed, league, key):
    if key == "ft_pct":
        val = league[key]+SHRINK*(off[key]-league[key])
    else:
        val = league[key]+SHRINK*(off[key]+allowed[key]-2*league[key])
    return max(0.,min(1.,val)) if key in PROBS else max(0.,val)


def factor_ppp(r):
    volume = (1+r["oreb_rate"]-r["tov_rate"])/(1+.44*r["ft_rate"])
    result = volume*(2*(1-r["three_share"])*r["two_pct"]
                     +3*r["three_share"]*r["three_pct"]+r["ft_rate"]*r["ft_pct"])
    return result if volume > 0 and result > 0 and math.isfinite(result) else None


def forecast_from_context(context, home, away, v1):
    league, teams = context
    ho, hd = teams[home]
    ao, ad = teams[away]
    pace = (ho["pace"]+ao["pace"])/2
    mid = (ho["ppp"]+ad["ppp"]+ao["ppp"]+hd["ppp"])/2
    direct = matchup(ho,ad,league,"ppp")+matchup(ao,hd,league,"ppp")
    rates = []
    components = []
    for off,allowed in ((ho,ad),(ao,hd)):
        r = {k:matchup(off,allowed,league,k) for k in
             ("two_pct","three_pct","three_share","ft_rate","ft_pct","tov_rate","oreb_rate")}
        f = factor_ppp(r)
        if f is None:
            return None
        rates.append(r); components.append(f)
    factor = sum(components)
    if min(pace,mid,direct,factor) <= 0:
        return None
    result = {"pace":pace,"midpoint_ppp":mid,"direct_ppp":direct,"factor_ppp":factor,
              "home_factor_rates":rates[0],"away_factor_rates":rates[1],
              "v1":v1}
    for label,ppp in (("midpoint",mid),("direct",direct),("factor",factor)):
        result[label+"_total"] = pace*ppp
        result[label+"_blend"] = (1-BLEND)*v1+BLEND*pace*ppp
    return result


def stable_conversion_forecast(pairs, cutoff, home, away, context, pred):
    """E2 only: season-to-date conversion; E1 is not modified."""
    league,_ = context
    profiles = {}
    for team in (home,away):
        prior = [p for p in pairs.values() if p.day<cutoff and team in (p.home.team,p.away.team)]
        if len(prior)<WINDOW:
            return None
        own,allowed=[],[]
        for p in prior:
            b,o=(p.home,p.away) if p.home.team==team else (p.away,p.home)
            own.append(b);allowed.append(o)
        profiles[team]=(pooled(own),pooled(allowed))
    if any(v is None for vs in profiles.values() for v in vs):
        return None
    ho,hd=profiles[home]; ao,ad=profiles[away]
    rates,parts=[],[]
    for side,off,allowed in (("home",ho,ad),("away",ao,hd)):
        r=dict(pred[side+"_factor_rates"])
        for k in ("two_pct","three_pct"):
            r[k]=matchup(off,allowed,league,k)
        f=factor_ppp(r)
        if f is None:
            return None
        rates.append(r);parts.append(f)
    ppp=sum(parts)
    total=pred["pace"]*ppp
    return {"stable_ppp":ppp,"stable_total":total,
            "stable_blend":(1-BLEND)*pred["v1"]+BLEND*total,
            "home_stable_rates":rates[0],"away_stable_rates":rates[1]}


def ledger_identity(r):
    d, h, a, ph = r.get("date"), norm(r.get("home")), norm(r.get("away")), r.get("phase")
    return (d,h,a,ph)


def forecast_rows(ledger, pairs, days):
    counts = Counter(ledger_identity(r) for r in ledger)
    rows, excluded, coverage = [], Counter(), []
    for d in days:
        for phase in PHASES:
            relevant = [r for r in ledger if r.get("date")==d and r.get("phase")==phase]
            n = Counter()
            for r in relevant:
                _,h,a,_ = ledger_identity(r)
                gen, rec, tip = [stamp(r.get(k)) for k in ("prediction_generated_at","recorded_at_utc","tip")]
                if (counts[ledger_identity(r)] != 1 or not h or not a or h==a
                        or norm(r.get("game")) != norm(str(r.get("away"))+" @ "+str(r.get("home")))
                        or not gen or not rec or not tip or not gen<=rec<tip
                        or tip.astimezone(EASTERN).date().isoformat()!=d):
                    excluded["invalid_or_ambiguous_ledger_record"] += 1
                    continue
                v1 = number(r.get("pred_total"))
                if v1 is None or v1 <= 0:
                    excluded["missing_v1_total"] += 1
                    continue
                cutoff = min(d,gen.astimezone(EASTERN).date().isoformat())
                context = prior_context(pairs,cutoff,h,a)
                pred = forecast_from_context(context,h,a,v1) if context else None
                if not pred:
                    excluded["missing_or_invalid_prior_context"] += 1
                    continue
                e2=stable_conversion_forecast(pairs,cutoff,h,a,context,pred)
                if e2 is None:
                    excluded["missing_e2_context"] += 1
                vac = [number(r.get(k)) for k in ("home_vac_minutes","away_vac_minutes")]
                group = ("30_or_more" if sum(vac)>=30 else "under_30") if (
                    r.get("injury_feed_healthy") is True and None not in vac and min(vac)>=0) else "unknown"
                rows.append({"date":d,"phase":phase,"game":r["game"],"home":h,"away":a,
                             "generated":r["prediction_generated_at"],"recorded":r["recorded_at_utc"],
                             "tip":r["tip"],"prior_cutoff":cutoff,"vacancy_group":group,
                             "line":number(r.get("market_total")),**pred,**(e2 or {})})
                n["valid_forecast"] += 1
            observed = {(d,h,a) for r in relevant for _,h,a,_ in [ledger_identity(r)] if (d,h,a) in pairs}
            actuals = sum(k[0]==d for k in pairs)
            coverage.append({"date":d,"phase":phase,"ledger_rows":len(relevant),
                             "final_box_games":actuals,"ledger_covered_final_games":len(observed),
                             "final_games_without_ledger":actuals-len(observed),
                             "valid_forecast":n["valid_forecast"]})
    return rows, excluded, coverage


def efficiency_bridge(expected, actual_box):
    """Hindsight-only symmetric allocation of individual team PPP error.

    Replace groups of expected rates with actuals in every subset. Average the
    marginal changes over all orderings (exact Shapley arithmetic). No inputs
    from this diagnostic are used to generate a forecast or evaluate the gate.
    """
    observed = pooled([actual_box])
    if observed is None:
        return None
    groups = tuple(BRIDGE_GROUPS)
    vals = {}
    for n in range(len(groups)+1):
        for sub in combinations(groups,n):
            rates = dict(expected)
            for group in sub:
                rates.update({k:observed[k] for k in BRIDGE_GROUPS[group]})
            val = factor_ppp(rates)
            if val is None:
                return None
            vals[frozenset(sub)] = val
    parts = {}
    for g in groups:
        others = [x for x in groups if x!=g]
        parts[g] = 0.
        for n in range(len(groups)):
            weight = math.factorial(n)*math.factorial(len(groups)-n-1)/math.factorial(len(groups))
            for sub in combinations(others,n):
                k = frozenset(sub)
                parts[g] += weight*(vals[k|{g}]-vals[k])
    expected_ppp, actual_ppp = vals[frozenset()], vals[frozenset(groups)]
    assert math.isclose(actual_ppp, observed["ppp"], abs_tol=1e-10)
    assert math.isclose(sum(parts.values()),actual_ppp-expected_ppp,abs_tol=1e-10)
    return {"expected_ppp":expected_ppp,"actual_ppp":actual_ppp,"components":parts}


def bridge_summary(rows):
    sides = [b for r in rows for b in r.get("factor_error_bridge",{}).values() if b is not None]
    return {"n_team_games":len(sides),
            "mean_abs_points_per_100_possessions":
                {g:mean(100*abs(b["components"][g]) for b in sides) for g in BRIDGE_GROUPS},
            "mean_signed_points_per_100_possessions":
                {g:mean(100*b["components"][g] for b in sides) for g in BRIDGE_GROUPS},
            "largest_abs_component_counts":dict(Counter(max(BRIDGE_GROUPS,key=lambda g:abs(b["components"][g]))
                                                       for b in sides))}


def shot_outcomes(box):
    c=box.counts
    return {"two_pct":[c["fgm"]-c["3pm"],c["fga"]-c["3pa"]],
            "three_pct":[c["3pm"],c["3pa"]]}


def grade(rows,pairs):
    graded = []
    for r in rows:
        p = pairs.get((r["date"],r["home"],r["away"]))
        if p is None:
            continue
        hc,ac = p.home.counts,p.away.counts
        actual,pace=hc["pts"]+ac["pts"],(hc["poss"]+ac["poss"])/2
        graded.append({**r,"actual":actual,"actual_pace":pace,"actual_ppp":actual/pace,
                       "shot_outcomes":{"home":shot_outcomes(p.home),"away":shot_outcomes(p.away)},
                       "factor_error_bridge":{
                           "home":efficiency_bridge(r["home_factor_rates"],p.home),
                           "away":efficiency_bridge(r["away_factor_rates"],p.away)}})
    return graded


def metrics(rows,key,actual="actual"):
    errors=[r[key]-r[actual] for r in rows if r.get(key) is not None]
    return {"n":len(errors),"mae":mean(abs(e) for e in errors),
            "rmse":math.sqrt(mean(e*e for e in errors)) if errors else None,"bias":mean(errors)}


def block_ci(rows,control,candidate="factor_blend"):
    by=defaultdict(list)
    for r in rows:
        by[r["date"]].append(abs(r[candidate]-r["actual"])-abs(r[control]-r["actual"]))
    blocks=[(sum(v),len(v)) for _,v in sorted(by.items())]
    diff=mean(e for vals in by.values() for e in vals)
    if len(blocks)<2:
        return {"delta":diff,"ci95":None}
    rng=random.Random(SEED)
    draws=[]
    for _ in range(DRAWS):
        b=[rng.choice(blocks) for _ in blocks]
        draws.append(sum(x[0] for x in b)/sum(x[1] for x in b))
    draws.sort()
    return {"delta":diff,"ci95":[draws[50],draws[1949]]}


def summary(rows):
    return {"n":len(rows),"dates":len({r["date"] for r in rows}),
            "totals":{k:metrics(rows,k) for k in (*PREDICTIONS,"line")},
            "combined_ppp":{k:metrics(rows,k,"actual_ppp") for k in
                            ("midpoint_ppp","direct_ppp","factor_ppp")},
            "pace":metrics(rows,"pace","actual_pace"),
            "factor_error_bridge":bridge_summary(rows),
            "factor_blend_minus_controls":{k:block_ci(rows,k) for k in CONTROLS}}


def gate(s,coverage,period):
    totals=s["totals"]
    m=totals["factor_blend"]["mae"]
    gains={k:(totals[k]["mae"]-m)/totals[k]["mae"] if m is not None and totals[k]["mae"] else None
           for k in CONTROLS}
    covered=sum(r["ledger_covered_final_games"] for r in coverage if r["phase"]=="ADJUSTED")
    frac=s["n"]/covered if covered else None
    ppp=s["combined_ppp"]
    checks={"prospective_only":period=="prospective","dates":s["dates"]>=MIN_DATES,
            "games":s["n"]>=MIN_GAMES,"coverage":frac is not None and frac>=MIN_COVERAGE,
            "mae_gain_vs_all":all(v is not None and v>=MIN_GAIN for v in gains.values()),
            "paired_ci_vs_all":all(v["ci95"] is not None and v["ci95"][1]<0
                                for v in s["factor_blend_minus_controls"].values()),
            "rmse_not_worse":m is not None and all(totals["factor_blend"]["rmse"]<=totals[k]["rmse"] for k in CONTROLS),
            "efficiency_mae_not_worse":ppp["factor_ppp"]["mae"] is not None and
                                       ppp["factor_ppp"]["mae"]<=ppp["direct_ppp"]["mae"]}
    return {"status":"REVIEW_REQUIRED" if all(checks.values()) else "HOLD",
            "checks":checks,"relative_mae_gain":gains,"matched_coverage":frac,
            "min":{"dates":MIN_DATES,"games":MIN_GAMES,"coverage":MIN_COVERAGE,"relative_mae_gain":MIN_GAIN},
            "promotion_authorized":False}


def shot_logloss(rows):
    """Evaluate predicted conversion against actual makes/attempts; no prediction input."""
    result={}
    for shot in ("two_pct","three_pct"):
        n=0;loss={"e1":0.,"e2":0.};squared={"e1":0.,"e2":0.}
        for r in rows:
            for side in ("home","away"):
                m,a=r["shot_outcomes"][side][shot]
                n+=a
                for key,suffix in (("e1","factor_rates"),("e2","stable_rates")):
                    p=min(max(r[side+"_"+suffix][shot],1e-12),1-1e-12)
                    loss[key]-=m*math.log(p)+(a-m)*math.log1p(-p)
                    squared[key]+=m*(1-p)**2+(a-m)*p**2
        result[shot]={"attempts":n,
                      "log_loss":{k:v/n if n else None for k,v in loss.items()},
                      "brier":{k:v/n if n else None for k,v in squared.items()}}
    return result


def e2_summary(rows):
    rs=[r for r in rows if "stable_blend" in r]
    return {"n":len(rs),"dates":len({r["date"] for r in rs}),
            "totals":{k:metrics(rs,k) for k in (*E2_CONTROLS,"stable_blend","stable_total")},
            "combined_ppp":{k:metrics(rs,k,"actual_ppp") for k in ("direct_ppp","factor_ppp","stable_ppp")},
            "stable_blend_minus_controls":{k:block_ci(rs,k,"stable_blend") for k in E2_CONTROLS},
            "shot_conversion":shot_logloss(rs)}


def e2_gate(s,coverage,period):
    totals=s["totals"];m=totals["stable_blend"]["mae"]
    gains={k:(totals[k]["mae"]-m)/totals[k]["mae"] if m is not None and totals[k]["mae"] else None
           for k in E2_CONTROLS}
    covered=sum(r["ledger_covered_final_games"] for r in coverage if r["phase"]=="ADJUSTED")
    frac=s["n"]/covered if covered else None
    ppp=s["combined_ppp"]
    checks={"prospective_only":period=="prospective","dates":s["dates"]>=MIN_DATES,
            "games":s["n"]>=MIN_GAMES,"coverage":frac is not None and frac>=MIN_COVERAGE,
            "mae_gain_vs_all":all(v is not None and v>=MIN_GAIN for v in gains.values()),
            "paired_ci_vs_all":all(v["ci95"] is not None and v["ci95"][1]<0
                                for v in s["stable_blend_minus_controls"].values()),
            "rmse_not_worse":m is not None and all(totals["stable_blend"]["rmse"]<=totals[k]["rmse"] for k in E2_CONTROLS),
            "efficiency_mae_not_worse":ppp["stable_ppp"]["mae"] is not None and
              all(ppp["stable_ppp"]["mae"]<=ppp[k]["mae"] for k in ("direct_ppp","factor_ppp"))}
    return {"status":"REVIEW_REQUIRED" if all(checks.values()) else "HOLD","checks":checks,
            "relative_mae_gain":gains,"matched_coverage":frac,
            "min":{"dates":MIN_DATES,"games":MIN_GAMES,"coverage":MIN_COVERAGE,"relative_mae_gain":MIN_GAIN},
            "promotion_authorized":False}


def evaluate(ledger,pairs,days,period,box_exclusions=None):
    forecasts,excluded,coverage=forecast_rows(ledger,pairs,days)
    rows=grade(forecasts,pairs)
    excluded["forecast_without_final_box"] = len(forecasts)-len(rows)
    for c in coverage:
        c["graded"]=sum(r["date"]==c["date"] and r["phase"]==c["phase"] for r in rows)
    by_phase={}
    for ph in PHASES:
        rs=[r for r in rows if r["phase"]==ph]
        by_phase[ph]={"overall":summary(rs),"e2":e2_summary(rs),
                      "vacancy":{v:summary([r for r in rs if r["vacancy_group"]==v])
                                 for v in ("under_30","30_or_more","unknown")},
                      "daily":{d:{"n":len(sub),"mae":{k:metrics(sub,k)["mae"] for k in PREDICTIONS}}
                               for d in days if (sub:=[r for r in rs if r["date"]==d])}}
    return {"version":VERSION,"period":period,"start":days[0],"end":days[-1],
            "prospective_from":PROSPECTIVE_FROM,"policy":"READ_ONLY_RESEARCH_NO_LIVE_CHANGES",
            "frozen":{"window":WINDOW,"league_min_games":LEAGUE_MIN_GAMES,"rate_shrink":SHRINK,"blend":BLEND},
            "box_exclusions":dict(box_exclusions or {}),"forecast_exclusions":dict(excluded),
            "coverage":coverage,"by_phase":by_phase,"review_gate":gate(by_phase["ADJUSTED"]["overall"],coverage,period),
            "e2_version":E2_VERSION,"e2_review_gate":e2_gate(by_phase["ADJUSTED"]["e2"],coverage,period),
            "rows":rows}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path("."))
    p.add_argument("--start");p.add_argument("--end")
    p.add_argument("--period",choices=("discovery","prospective"))
    p.add_argument("--forecast-date")
    args=p.parse_args()
    if args.forecast_date:
        if args.start or args.end or args.period or not iso_day(args.forecast_date):
            p.error("forecast-date requires a valid date and no evaluation arguments")
        days=[args.forecast_date]
    else:
        if not all((args.start,args.end,args.period)):
            p.error("provide start, end and period")
        days=day_range(args.start,args.end,args.period)
    with (args.root/"data/raw/espn_current_team_box_2026.csv").open(newline="",encoding="utf-8") as f:
        pairs,invalid=paired_boxes(csv.DictReader(f))
    ledger=[json.loads(line) for line in (args.root/"data/history/nba_game_predictions.jsonl").read_text().splitlines() if line.strip()]
    if args.forecast_date:
        rows,excluded,_=forecast_rows(ledger,pairs,days)
        report={"version":VERSION,"mode":"UNGRADED_REPLAY_NOT_LIVE_EVIDENCE","date":days[0],
                "forecast_exclusions":dict(excluded),"rows":rows}
    else:
        report=evaluate(ledger,pairs,days,args.period,invalid)
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
