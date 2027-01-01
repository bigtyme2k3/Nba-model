"""Fixed-input usage-only ablation through the actual archived V1 prop estimator.

Keeps original V1 parity, fixed quote, and independent frozen M2 minutes arm.
No collectors, fixture mutation, calibration/qualification changes or publication.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import subprocess
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.minutes_prop_replay import run, summarize, fixed_quote_probability, STATS, FROZEN_WEIGHT, stable_id
from minutes_calibration import number, stamp, box_index, game_key, pretip, truth
from minutes_v2_study import BOOTSTRAP_DRAWS, BOOTSTRAP_SEED
from teams import TEAM_ALIASES

POLICY="OFFLINE_USAGE_ONLY_FACTORIAL_V1"
# M1: original minutes and redistributed usage. U0: original minutes and base usage.
# M2: frozen shrink with redistributed usage. M2U0: same M2 minutes, base usage.
ARMS=("M1","U0","M2","M2U0")


def same(a,b,tol=1e-9):
    return a is not None and b is not None and math.isclose(a,b,rel_tol=0.,abs_tol=tol)


def extension(result, player, row, features, model, quote, calibrate, profile, adjustment):
    """Append two usage-only controls. Fail closed without affecting prior M2 parity."""
    def reject(reason):
        return {**result,"usage_replay_status":reason}
    if not profile:
        return reject("MISSING_ARCHIVED_PROFILE")
    t=TEAM_ALIASES.get(str(player.get("team","")))
    pt=TEAM_ALIASES.get(str(profile.get("team","")))
    if not t or pt!=t:
        return reject("PROFILE_TEAM_MISMATCH")
    ident=stable_id(profile.get("archive_player_id"))
    if ident is None:
        return reject("MISSING_OR_AMBIGUOUS_ARCHIVED_ID")
    if not {"usage","usage_pace"} & set(features):
        return reject("MODEL_HAS_NO_USAGE_FEATURE")
    # Exactly the prior-profile fallback that V1's runner used.
    base=number(profile.get("usage"))
    if base is None:
        base=.20
    archived=number(row.get("usage"))
    pace=number(row.get("avg_pace"))
    archived_pace=number(row.get("usage_pace"))
    if None in (base,archived,pace,archived_pace) or not 0<base<=1 or not 0<archived<=1 or pace<=0:
        return reject("INVALID_USAGE_INPUT")
    if not same(archived_pace,archived*pace/99):
        return reject("USAGE_PACE_PARITY_FAILED")
    if adjustment:
        at=TEAM_ALIASES.get(str(adjustment.get("team","")))
        if at!=t:
            return reject("ADJUSTMENT_TEAM_MISMATCH")
        recorded_base=number(adjustment.get("base_usage"))
        recorded_adjusted=number(adjustment.get("adjusted_usage"))
        # The dated adjustment table records rounded base usage. A mismatch
        # means it is not the same profile/adjustment input; don't infer one.
        if not same(recorded_base,base,tol=.000051) or not same(recorded_adjusted,archived):
            return reject("ADJUSTMENT_USAGE_PARITY_FAILED")
    elif not same(base,archived):
        return reject("UNEXPLAINED_USAGE_CHANGE")
    changed=not same(base,archived)
    predictions=dict(result["predictions"])
    probabilities=dict(result["probabilities"])
    for control,arm in (("M1","U0"),("M2","M2U0")):
        if not changed:
            predictions[arm]=predictions[control]
            probabilities[arm]=probabilities[control]
            continue
        # Preserve historical rolling stats and all other inputs. usage_pace is
        # deterministically derived from usage and same pace, so change both.
        candidate={**row,"minutes":result["minutes"][control],"usage":base,"usage_pace":base*pace/99.}
        try:
            pred=float(model.predict(pd.DataFrame([candidate],columns=list(features)))[0])
        except (ValueError,TypeError,KeyError,IndexError):
            return reject("COUNTERFACTUAL_PREDICTION_FAILED")
        if not math.isfinite(pred):
            return reject("NONFINITE_COUNTERFACTUAL")
        predictions[arm]=round(pred,2)
        probabilities[arm]=fixed_quote_probability(pred,quote,calibrate)
    return {**result,"usage_replay_status":"MATCHED","usage_input_changed":changed,
            "base_usage":base,"archived_usage":archived,"archive_player_id":ident,"archive_team":t,
            "predictions":predictions,"probabilities":probabilities}


def paired_interval(rows, candidate, control):
    blocks=defaultdict(lambda:[0.,0])
    for r in rows:
        block=blocks[r["date"]]
        block[0]+=abs(r["predictions"][candidate]-r["actual"])-abs(r["predictions"][control]-r["actual"])
        block[1]+=1
    if not rows:
        return {"n":0,"dates":0,"mae_diff":None,"status":"INSUFFICIENT_DATES"}
    out={"n":len(rows),"dates":len(blocks),"mae_diff":sum(b[0] for b in blocks.values())/len(rows)}
    if len(blocks)<2:
        return {**out,"status":"INSUFFICIENT_DATES"}
    rng=random.Random(BOOTSTRAP_SEED)
    dates=sorted(blocks)
    samples=[]
    for _ in range(BOOTSTRAP_DRAWS):
        draw=[blocks[rng.choice(dates)] for _ in dates]
        samples.append(sum(b[0] for b in draw)/sum(b[1] for b in draw))
    samples.sort()
    return {**out,"status":"OK","ci95":[samples[int(.025*len(samples))],samples[int(.975*len(samples))-1]]}


def comparison(rows):
    matched=[r for r in rows if r.get("usage_replay_status")=="MATCHED"
             and all(number(r.get("predictions",{}).get(a)) is not None for a in ARMS)]
    changed=[r for r in matched if r.get("usage_input_changed") is True]
    def group(rr):
        unique={(r["date"],r["game"],r["player"]):r for r in rr}
        deltas=[r["archived_usage"]-r["base_usage"] for r in unique.values()]
        return {"n":len(rr),"player_games":len(unique),
                "mean_usage_delta_percentage_points":100*sum(deltas)/len(deltas) if deltas else None,
                "by_stat":summarize(rr,arms=ARMS),
                "paired_usage_mae":{stat:{"original_minutes":paired_interval([r for r in rr if r["stat"]==stat],"U0","M1"),
                                         "m2_minutes":paired_interval([r for r in rr if r["stat"]==stat],"M2U0","M2")}
                                    for stat in sorted(STATS)}}
    return {"v1_parity_graded":len(rows),"usage_status_counts":dict(Counter(r.get("usage_replay_status","MISSING_EXTENSION") for r in rows)),
            "all_matched":group(matched),"changed_usage_only":group(changed)}



def reconcile_played_identity(rows, boxes, day):
    actual=box_index(boxes,str(day))
    out=[]
    for r in rows:
        if r.get("usage_replay_status")!="MATCHED":
            out.append(r); continue
        b=actual.get(game_key(r["game"],r["player"]))
        bt=TEAM_ALIASES.get((str(b.get("team_location",""))+" "+str(b.get("team_name",""))).strip()) if b else None
        if (not b or bt!=r.get("archive_team") or stable_id(b.get("player_id"))!=r.get("archive_player_id")):
            out.append({**r,"usage_replay_status":"RESULT_ID_OR_TEAM_MISMATCH"})
        else:
            out.append(r)
    return out


def rejected_archive(repo,commit,day,reason):
    # A known failed archive must still block an older successful game replay.
    # Read its original pre-tip forecast and commit times, never substitute data.
    if not re.fullmatch(r"[0-9a-f]{40}",commit):
        raise ValueError("Require full immutable commit SHA")
    generated_commit=subprocess.check_output(["git","show","-s","--format=%cI",commit],cwd=repo,text=True).strip()
    forecast=json.loads(subprocess.check_output(["git","show",f"{commit}:predictions/pretip_{day}.json"],cwd=repo))
    generated=forecast.get("generated")
    if forecast.get("date")!=str(day) or stamp(generated) is None or stamp(generated_commit) is None or stamp(generated_commit)<stamp(generated):
        raise ValueError("Cannot establish rejected archive provenance")
    games=[g for g in forecast["games"] if pretip(generated,g.get("tip")) and pretip(generated_commit,g.get("tip"))]
    return {"policy":POLICY,"mode":"REJECTED_ARCHIVE_NO_GRADED_ROWS","eligible":False,
            "archive_commit":commit,"date":str(day),"archive_generated":generated,
            "frozen_weight":FROZEN_WEIGHT,"game_keys":[f"{g['away']['name']} @ {g['home']['name']}" for g in games],
            "rejection_reason":reason,"archive_prop_rows":sum(len(p.get("props",{})) for g in games for p in g.get("props",[])),
            "parity_matched":0,"graded":0,"rows":[],"usage_comparison":comparison([])}


def run_usage(repo, commit, day, box_path, scores_path=None, *, capture_extension=extension):
    try:
        old=run(repo,commit,day,box_path,scores_path,capture_extension=capture_extension)
    except (ValueError,subprocess.CalledProcessError) as exc:
        return rejected_archive(repo,commit,day,str(exc) if isinstance(exc,ValueError) else "Missing immutable archive input")
    path=Path(scores_path) if scores_path else Path(box_path).with_name(f"scores_{day}.csv")
    with path.open(newline="",encoding="utf-8") as f:
        scores=[r for r in csv.DictReader(f) if r.get("game_date")==str(day) and r.get("game_id")]
    counts=Counter(r["game_id"] for r in scores)
    final={r["game_id"] for r in scores if counts[r["game_id"]]==1 and truth(r.get("is_final"))}
    with Path(box_path).open(newline="",encoding="utf-8") as f:
        old["rows"]=reconcile_played_identity(old["rows"],[r for r in csv.DictReader(f) if r.get("game_id") in final],day)
    return {**old,"policy":POLICY,"mode":"ARCHIVED_USAGE_ABLATION_NOT_LIVE_CAPTURE",
            "usage_comparison":comparison(old["rows"]),
            "limitations":["Frozen M2 minutes and original minutes each have a paired usage-only control.",
                           "No changes to observed historical rolling rates, model or fixed selected quote.",
                           "Unchanged usage rows are visible; changed-usage cohort is essential.",
                           "Reconstructed evidence, no model promotion or direct stat-rate intervention."]}


def aggregate(reports):
    # Use the most recent whole pre-tip game snapshot, even if no rows passed.
    by_game=defaultdict(list)
    for r in reports:
        if (r.get("policy")!=POLICY or r.get("eligible") is not False or r.get("frozen_weight")!=FROZEN_WEIGHT
                or not r.get("archive_commit") or not isinstance(r.get("game_keys"),list)):
            raise ValueError("Invalid usage replay report")
        generated=stamp(r.get("archive_generated"))
        if generated is None:
            raise ValueError("Missing timestamp")
        for game in r["game_keys"]:
            by_game[(r["date"],game)].append((generated,r))
    chosen,exclusions=[],Counter()
    for (day,game),options in sorted(by_game.items()):
        max_time=max(t for t,_ in options)
        latest=[r for t,r in options if t==max_time]
        if len(latest)!=1:
            exclusions["AMBIGUOUS_LATEST_GAME"]+=1
            continue
        if latest[0].get("mode")=="REJECTED_ARCHIVE_NO_GRADED_ROWS":
            exclusions["LATEST_ARCHIVE_REJECTED"]+=1
        chosen.extend(r for r in latest[0]["rows"] if r["game"]==game and r["date"]==day)
    return {"policy":POLICY,"mode":"AGGREGATED_USAGE_ABLATION","eligible":False,
            "game_snapshots":len(by_game),"excluded_games":dict(exclusions),
            "archive_status_counts":dict(Counter(r["mode"] for r in reports)),
            "archive_rejections":[{"archive_commit":r["archive_commit"],"date":r["date"],"reason":r["rejection_reason"]}
                                  for r in reports if r.get("mode")=="REJECTED_ARCHIVE_NO_GRADED_ROWS"],
            "used_dates":sorted({r["date"] for r in chosen}),
            "usage_comparison":comparison(chosen)}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path,default=ROOT)
    p.add_argument("--commit")
    p.add_argument("--date",type=date.fromisoformat)
    p.add_argument("--results-box",type=Path)
    p.add_argument("--scores",type=Path)
    p.add_argument("--aggregate",nargs="+",type=Path)
    a=p.parse_args()
    if a.aggregate:
        if a.commit or a.date or a.results_box or a.scores:
            p.error("--aggregate is a separate mode")
        r=aggregate([json.loads(f.read_text()) for f in a.aggregate])
    else:
        if not (a.commit and a.date and a.results_box):
            p.error("--commit, --date and --results-box are required")
        r=run_usage(a.repo,a.commit,a.date,a.results_box,a.scores)
    print(json.dumps(r,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
