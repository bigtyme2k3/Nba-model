"""T1 fixed direct team scoring research. Local replay, stdout only."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from teams import TEAM_NAMES, normalize_team

VERSION = "T1_TEAM_SCORE_RIDGE_FIXED_2026_12_23"
CLEAN_FROM = "2026-10-27"
PROSPECTIVE_FROM = "2026-12-24"
DISCOVERY_END = "2026-12-22"
WINDOW, MIN_HISTORY, MIN_LEAGUE, PENALTY, BLEND = 35, 10, 60, 10.0, .5
MIN_DATES, MIN_GAMES, MIN_COVERAGE, MIN_GAIN = 21, 150, .90, .01
SEED, DRAWS = 20261223, 2000
EASTERN = ZoneInfo("America/New_York")
PHASES = ("EARLY", "ADJUSTED")
NAMES = ("v1", "ppg", "ppg_blend", "t1", "t1_blend")
TEAMS = {name: i for i, name in enumerate(TEAM_NAMES)}
DIM = 2 + 2 * len(TEAMS)


def number(value):
    if isinstance(value, bool):
        return None
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError, OverflowError):
        return None


def iso_day(value):
    try:
        return date.fromisoformat(str(value)).isoformat() == value
    except ValueError:
        return False


def stamp(value):
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return d if d.utcoffset() is not None else None
    except (ValueError, TypeError):
        return None


@dataclass(frozen=True)
class Game:
    day: str
    gid: str
    home: str
    away: str
    hs: float
    aws: float

    @property
    def key(self):
        return (self.day, self.home, self.away)


def valid_teams(home, away):
    return home in TEAMS and away in TEAMS and home != away


def final_games(rows):
    """Reject ambiguous IDs, date/team overlaps and inconsistent score identities."""
    invalid = Counter()
    staged = []
    ids, teams = Counter(), Counter()
    for r in rows:
        day = r.get("game_date")
        if not iso_day(day) or day < CLEAN_FROM:
            invalid["outside_clean_era_or_invalid_date"] += 1
            continue
        if str(r.get("is_final")).lower() != "true":
            invalid["not_final"] += 1
            continue
        if str(r.get("in_progress")).lower() != "false":
            invalid["conflicting_final_status"] += 1
            continue
        h, a = (normalize_team(str(r.get(k) or "")) for k in ("home_team", "away_team"))
        hs, aws, total, margin = (number(r.get(k)) for k in ("home_score", "away_score", "actual_total", "actual_spread"))
        gid = r.get("game_id")
        if gid:
            ids[str(gid)] += 1
        if valid_teams(h, a):
            teams[day, h] += 1
            teams[day, a] += 1
        if (not gid or not valid_teams(h, a) or None in (hs, aws, total, margin)
                or min(hs, aws) <= 0 or not hs.is_integer() or not aws.is_integer()
                or hs == aws or total != hs + aws or margin != hs - aws):
            invalid["invalid_final_score_or_team"] += 1
            continue
        staged.append(Game(day, str(gid), h, a, hs, aws))
    out = {}
    for g in staged:
        if ids[g.gid] != 1 or any(teams[g.day, t] != 1 for t in (g.home, g.away)):
            invalid["ambiguous_final_game"] += 1
            continue
        out[g.key] = g
    return out, invalid


def forecast_groups(rows, start, end):
    groups = defaultdict(list)
    invalid = Counter()
    for r in rows:
        day, phase = r.get("date"), r.get("phase")
        if not iso_day(day) or phase not in PHASES:
            invalid["invalid_archive_date_or_phase"] += 1
            continue
        if not start <= day <= end:
            continue
        h, a = (normalize_team(str(r.get(k) or "")) for k in ("home", "away"))
        if not valid_teams(h, a):
            invalid["invalid_archive_teams"] += 1
            continue
        groups[phase, day, h, a].append(r)
    return groups, invalid


def cutoff_for(r):
    g, rec, tip = (stamp(r.get(k)) for k in ("prediction_generated_at", "recorded_at_utc", "tip"))
    if None in (g, rec, tip) or not g <= rec < tip:
        return None
    day = r.get("date")
    if tip.astimezone(EASTERN).date().isoformat() != day:
        return None
    return min(day, g.astimezone(EASTERN).date().isoformat())


def score_pair(total, margin):
    t, m = number(total), number(margin)
    if t is None or m is None or t <= 0 or abs(m) >= t:
        return None
    return ((t + m)/2, (t - m)/2)


def design(home, team, opp):
    x = np.zeros(DIM)
    x[0], x[1] = 1., .5 if home else -.5
    x[2 + TEAMS[team]] = 1.
    x[2 + len(TEAMS) + TEAMS[opp]] = 1.
    return x


def fit_prior(games, cutoff):
    low = (date.fromisoformat(cutoff) - timedelta(days=WINDOW)).isoformat()
    history = sorted((g for g in games.values() if low <= g.day < cutoff), key=lambda g:(g.day,g.gid))
    if len(history) < MIN_LEAGUE:
        return None
    x, y, team_history = [], [], defaultdict(list)
    for g in history:
        x.extend((design(True, g.home, g.away), design(False, g.away, g.home)))
        y.extend((g.hs, g.aws))
        team_history[g.home].append((g.hs, g.aws))
        team_history[g.away].append((g.aws, g.hs))
    x, y = np.asarray(x), np.asarray(y)
    ridge = np.diag([0., 0.] + [PENALTY]*(DIM-2))
    try:
        coef = np.linalg.solve(x.T @ x + ridge, x.T @ y)
    except np.linalg.LinAlgError:
        return None
    if not np.all(np.isfinite(coef)):
        return None
    home_adv = sum(g.hs-g.aws for g in history)/len(history)
    return coef, team_history, home_adv, len(history)


def direct_predictions(context, home, away):
    if context is None:
        return None
    coef, histories, venue, n = context
    h, a = histories.get(home, []), histories.get(away, [])
    if min(len(h),len(a)) < MIN_HISTORY:
        return None
    h, a = h[-MIN_HISTORY:], a[-MIN_HISTORY:]
    ppg = ((sum(p[0] for p in h)+sum(p[1] for p in a))/(2*MIN_HISTORY)+venue/2,
           (sum(p[0] for p in a)+sum(p[1] for p in h))/(2*MIN_HISTORY)-venue/2)
    t1 = (float(design(True,home,away) @ coef), float(design(False,away,home) @ coef))
    if any(not math.isfinite(v) or v <= 0 for v in (*ppg,*t1)):
        return None
    return ppg,t1,n


def mean(values):
    values = list(values)
    return sum(values)/len(values) if values else None


def predict(row, home, away, games, cache):
    cutoff = cutoff_for(row)
    if cutoff is None:
        return None, "unverified_pretip"
    v1 = score_pair(row.get("pred_total"), row.get("pred_home_margin"))
    if v1 is None:
        return None, "missing_v1_pair"
    if cutoff not in cache:
        cache[cutoff] = fit_prior(games, cutoff)
    p = direct_predictions(cache[cutoff], home, away)
    if p is None:
        return None, "insufficient_prior_history_or_fit"
    ppg,t1,n = p
    mix = lambda other: tuple((1-BLEND)*u + BLEND*v for u,v in zip(v1,other))
    line = number(row.get("market_home_line"))
    market = score_pair(row.get("market_total"), -line if line is not None else None)
    return {"cutoff":cutoff, "training_games":n, "forecasts":{"v1":v1,"ppg":ppg,"ppg_blend":mix(ppg),
             "t1":t1,"t1_blend":mix(t1)}, "market_implied":market}, None


def metrics(rows, name):
    errors = [pred-actual for r in rows for pred,actual in zip(r["forecasts"][name],r["actual"])]
    if not errors:
        return {"games":0,"team_scores":0,"mae":None,"rmse":None,"bias":None,
                "home_mae":None,"away_mae":None,"total_mae":None,"margin_mae":None}
    return {"games":len(rows), "team_scores":len(errors), "mae":mean(abs(e) for e in errors),
            "rmse":math.sqrt(mean(e*e for e in errors)), "bias":mean(errors),
            "home_mae":mean(abs(r["forecasts"][name][0]-r["actual"][0]) for r in rows),
            "away_mae":mean(abs(r["forecasts"][name][1]-r["actual"][1]) for r in rows),
            "total_mae":mean(abs(sum(r["forecasts"][name])-sum(r["actual"])) for r in rows),
            "margin_mae":mean(abs((r["forecasts"][name][0]-r["forecasts"][name][1])-
                                  (r["actual"][0]-r["actual"][1])) for r in rows)}


def market_metrics(rows):
    matched = [r for r in rows if r["market_implied"] is not None]
    out = {"games":len(matched),"team_scores":2*len(matched),
           "mae":mean(abs(p-a) for r in matched for p,a in zip(r["market_implied"],r["actual"])),
           "paired":{}}
    for name in NAMES:
        grades = []
        for r in matched:
            for p,m,a in zip(r["forecasts"][name],r["market_implied"],r["actual"]):
                if abs(p-m)>1e-9 and abs(a-m)>1e-9:
                    grades.append((p>m)==(a>m))
        out["paired"][name]={"mae":metrics(matched,name)["mae"],"direction_n":len(grades),
                             "direction_correct":sum(grades), "direction_rate":mean(grades)}
    return out


def paired_ci(rows, candidate, baseline):
    days = defaultdict(list)
    for r in rows:
        for p,b,a in zip(r["forecasts"][candidate],r["forecasts"][baseline],r["actual"]):
            days[r["date"]].append(abs(p-a)-abs(b-a))
    if len(days)<2:
        return None
    blocks = [(sum(v),len(v)) for _,v in sorted(days.items())]
    rng = random.Random(SEED)
    draws=[]
    for _ in range(DRAWS):
        picked=rng.choices(blocks,k=len(blocks))
        draws.append(sum(v[0] for v in picked)/sum(v[1] for v in picked))
    draws.sort()
    return [draws[int(.025*(DRAWS-1))],draws[int(.975*(DRAWS-1))]]


def summarize(rows):
    perf={name:metrics(rows,name) for name in NAMES}
    comparisons={}
    for base in ("v1","ppg_blend"):
        a,b=perf["t1_blend"]["mae"],perf[base]["mae"]
        comparisons[base]={"delta_mae":a-b if a is not None else None,
                           "relative_gain":(b-a)/b if a is not None and b else None,
                           "paired_date_ci95":paired_ci(rows,"t1_blend",base)}
    return {"games":len(rows),"dates":len({r["date"] for r in rows}),"metrics":perf,
            "market":market_metrics(rows),"comparisons":comparisons}


def review(summary,coverage,period):
    m=summary["metrics"]
    tests={"min_dates":summary["dates"]>=MIN_DATES,"min_games":summary["games"]>=MIN_GAMES,
           "coverage":coverage is not None and coverage>=MIN_COVERAGE}
    for b in ("v1","ppg_blend"):
        c=summary["comparisons"][b]
        tests[b+"_gain"]=c["relative_gain"] is not None and c["relative_gain"]>=MIN_GAIN
        tests[b+"_ci"]=c["paired_date_ci95"] is not None and c["paired_date_ci95"][1]<0
        tests[b+"_rmse"]=m["t1_blend"]["rmse"] is not None and m["t1_blend"]["rmse"]<=m[b]["rmse"]
    tests["standalone_vs_ppg"]=m["t1"]["mae"] is not None and m["t1"]["mae"]<=m["ppg"]["mae"]
    for key in ("total_mae","margin_mae"):
        tests[key+"_not_worse"]=m["t1_blend"][key] is not None and m["t1_blend"][key]<=m["v1"][key]
    return {"status":"HOLD","period":period,"prospective_review_eligible":period=="prospective" and all(tests.values()),
            "checks":tests,"prospective_priority_from_discovery":period=="discovery" and all(tests[k] for k in
                           ("v1_gain","ppg_blend_gain","v1_ci","ppg_blend_ci","standalone_vs_ppg"))}


def evaluate(games,archive,start,end,period,forecast_only=False):
    if not iso_day(start) or not iso_day(end) or end<start:
        raise ValueError("ordered ISO dates required")
    if period not in ("discovery", "prospective"):
        raise ValueError("unknown research period")
    if not forecast_only and (period=="discovery" and (start<"2026-11-17" or end>DISCOVERY_END) or
                              period=="prospective" and start<PROSPECTIVE_FROM):
        raise ValueError("discovery ends Dec 22; prospective replay starts Dec 24")
    groups, invalid=forecast_groups(archive,start,end)
    excluded={phase:Counter() for phase in PHASES}
    denominators=Counter()
    cache={}
    results=[]
    for (phase,day,home,away),stored in sorted(groups.items()):
        # No target outcome lookup at all in forecast-only mode.
        actual_game=None if forecast_only else games.get((day,home,away))
        if not forecast_only:
            if actual_game is None:
                excluded[phase]["no_valid_final"]+=1
                continue
            denominators[phase]+=1
        if len(stored)!=1:
            excluded[phase]["duplicate_phase_key"]+=1
            continue
        pred,reason=predict(stored[0],home,away,games,cache)
        if reason:
            excluded[phase][reason]+=1
            continue
        row={"date":day,"phase":phase,"home":home,"away":away,"tip":stored[0].get("tip"),
             "prediction_generated_at":stored[0].get("prediction_generated_at"),
             "recorded_at_utc":stored[0].get("recorded_at_utc"),**pred}
        if not forecast_only:
            row["actual"]=(actual_game.hs,actual_game.aws)
        results.append(row)
    out={"version":VERSION,"period":"ungraded_forecast_replay" if forecast_only else period,
         "start":start,"end":end,"method":"ARCHIVED_REPLAY_RESEARCH_ONLY",
         "archive_invalid":dict(invalid),"exclusions":{k:dict(v) for k,v in excluded.items()},"rows":results}
    if forecast_only:
        return out
    out["phases"]={}
    for phase in PHASES:
        cohort=[r for r in results if r["phase"]==phase]
        report=summarize(cohort)
        coverage=len(cohort)/denominators[phase] if denominators[phase] else None
        report.update({"archive_with_valid_finals":denominators[phase],"matched_coverage":coverage,
                       "review":review(report,coverage,period)})
        if period=="discovery":
            report["chronological_blocks"]={label:summarize([r for r in cohort if lo<=r["date"]<=hi])
                                             for label,lo,hi in (("earlier","2026-11-17","2026-12-08"),
                                                                 ("later","2026-12-09","2026-12-22"))}
        out["phases"][phase]=report
    return out


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path("."))
    p.add_argument("--start",default="2026-11-17")
    p.add_argument("--end",default=DISCOVERY_END)
    p.add_argument("--period",choices=("discovery","prospective"),default="discovery")
    p.add_argument("--forecast-date")
    p.add_argument("--source-commit")
    a=p.parse_args()
    f=a.root/"data/raw/scores.csv"
    ledger=a.root/"data/history/nba_game_predictions.jsonl"
    with f.open(newline="",encoding="utf-8") as fh:
        games,invalid=final_games(csv.DictReader(fh))
    rows=[json.loads(l) for l in ledger.read_text().splitlines() if l.strip()]
    out=evaluate(games,rows,a.forecast_date or a.start,a.forecast_date or a.end,a.period,bool(a.forecast_date))
    out["provenance"]={"source_commit":a.source_commit,"final_scores_sha256":hashlib.sha256(f.read_bytes()).hexdigest(),
                       "game_ledger_sha256":hashlib.sha256(ledger.read_bytes()).hexdigest(),
                       "final_score_exclusions":dict(invalid)}
    print(json.dumps(out,allow_nan=False,sort_keys=True,indent=2))


if __name__=="__main__":
    main()
