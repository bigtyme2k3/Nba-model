"""Offline, fixed-input M2 prop replay from an immutable pre-tip Git commit.

Never runs collectors, training, qualification changes, or writes forecast artifacts.
Requires the archived V1 prediction to reproduce before scoring a challenger.
See MINUTES_PROP_REPLAY.md. Outputs JSON to stdout only.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import json
import math
import os
import pickle
import re
import random
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from minutes_calibration import actual_stat, box_index, game_key, pretip, stamp, number, truth, norm
from minutes_v2_study import FROZEN_WEIGHT, PROSPECTIVE_FROM, BOOTSTRAP_DRAWS, BOOTSTRAP_SEED

POLICY = "OFFLINE_M2_MINUTES_ONLY_REPLAY_V1"
ARMS = ("M0", "M1", "M2")
STATS = {"PTS", "REB", "AST", "THREES", "PRA"}


def fixed_quote_probability(projection, quote, calibrate):
    """Same V1-selected exact quote/side/line and original residual sigma for every arm."""
    if quote is None:
        return None
    line, sigma, market = (number(quote.get(k)) for k in ("line", "sigma", "market_probability"))
    side = quote.get("side")
    if line is None or sigma is None or sigma <= 0 or market is None or not 0 < market < 1 or side not in {"OVER", "UNDER"}:
        return None
    over = 0.5 * (1 - math.erf((line - projection) / (sigma * math.sqrt(2))))
    raw = over if side == "OVER" else 1 - over
    return {"raw": round(raw, 4), "calibrated": round(float(calibrate(raw, market)), 4)}


def capture(player, target, row, features, model, pred, quote, calibrate):
    """Re-run the exact estimator with only the final minutes feature replaced.

    Frozen M2 uses the same rounded archived endpoints as minutes_v2_study.
    M0 has the same archived (pre-fatigue) baseline; M1 keeps its exact model input.
    Neither candidate changes usage, injury state, features, or the reference quote.
    """
    base, adjusted, model_minutes = (number(v) for v in (player.get("base_proj_min"), player.get("proj_min"), row.get("minutes")))
    if (None in (base, adjusted, model_minutes) or not 0 < base <= 48 or not 0 < adjusted <= 48
            or abs(model_minutes - adjusted) > .051 or "minutes" not in features):
        return None
    mins = {"M0": base, "M1": model_minutes, "M2": base + FROZEN_WEIGHT * (adjusted - base)}
    predictions = {"M1": float(pred)}
    for arm in ("M0", "M2"):
        candidate = {**row, "minutes": mins[arm]}
        predictions[arm] = float(model.predict(pd.DataFrame([candidate], columns=list(features)))[0])
    if not all(math.isfinite(p) for p in predictions.values()):
        return None
    return {"player": player["player"], "stat": target.upper(), "role": player.get("projected_role"),
            "injury_status": player.get("injury_status"), "archived_adjusted_minutes": adjusted,
            "minutes": mins, "predictions": {k: round(v, 2) for k,v in predictions.items()},
            "quote": ({k: quote.get(k) for k in ("book_key", "side", "line", "price", "market_probability", "sigma")} if quote else None),
            "probabilities": {k: fixed_quote_probability(v, quote, calibrate) for k,v in predictions.items()}}


def matches_archive(row, original_player, original):
    """Fail closed if original model/feature/quote reconstruction doesn't match archive."""
    if (row["predictions"]["M1"] != number(original.get("pred"))
            or row["minutes"]["M0"] != number(original_player.get("base_proj_min"))
            or row["archived_adjusted_minutes"] != number(original_player.get("proj_min"))):
        return False
    q = row["quote"]
    if q is None:
        return original.get("book_key") is None and original.get("odds") is None
    p = row["probabilities"]["M1"]
    return bool(p is not None and q["book_key"] == original.get("book_key")
                and q["side"] == original.get("offer_side") and q["line"] == original.get("line")
                and q["price"] == original.get("odds") and round(q["market_probability"], 4) == original.get("market_probability")
                and round(q["sigma"], 4) == original.get("sigma")
                and p["raw"] == original.get("raw_model_probability") and p["calibrated"] == original.get("model_probability"))


def grade(rows, box_rows, target):
    """One unique game/player/stat, played-only, matched actuals; no fabricated DNP zeroes."""
    actuals = box_index(box_rows, target)
    groups = defaultdict(list)
    for r in rows:
        groups[(*game_key(r["game"], r["player"]), r["stat"])].append(r)
    out, excluded = [], Counter()
    for (g, p, stat), group in groups.items():
        if len(group) != 1:
            excluded["AMBIGUOUS_FORECAST"] += len(group); continue
        r = group[0]
        b = actuals.get((g, p))
        if b is None or truth(b.get("did_not_play")) or (number(b.get("minutes")) or 0) <= 0:
            excluded["NO_UNIQUE_PLAYED_BOX"] += 1; continue
        actual = actual_stat(b, stat)
        if actual is None or actual < 0:
            excluded["MISSING_STAT"] += 1; continue
        q = r["quote"]
        win = None if q is None or q["line"] == actual else int((actual > q["line"]) == (q["side"] == "OVER"))
        out.append({**r, "actual": actual, "actual_minutes": number(b.get("minutes")), "win": win})
    return out, dict(excluded)


def summarize(rows, arms=ARMS):
    def metric(group, arm):
        errors = [r["predictions"][arm] - r["actual"] for r in group]
        priced = [r for r in group if r["win"] is not None and all(r["probabilities"][a] is not None for a in arms)]
        result = {"n": len(errors), "mae": sum(map(abs, errors))/len(errors) if errors else None,
                  "bias": sum(errors)/len(errors) if errors else None, "priced_n": len(priced)}
        clip = lambda p: max(1e-6, min(1-1e-6, p))
        for field in ("raw", "calibrated"):
            pairs = [(r["probabilities"][arm][field], r["win"]) for r in priced]
            result[field + "_brier"] = sum((p-y)**2 for p,y in pairs)/len(pairs) if pairs else None
            result[field + "_log_loss"] = -sum(y*math.log(clip(p))+(1-y)*math.log(clip(1-p)) for p,y in pairs)/len(pairs) if pairs else None
        market_pairs = [(r["quote"]["market_probability"], r["win"]) for r in priced]
        result["market_brier"] = sum((p-y)**2 for p,y in market_pairs)/len(market_pairs) if market_pairs else None
        result["market_log_loss"] = -sum(y*math.log(clip(p))+(1-y)*math.log(clip(1-p)) for p,y in market_pairs)/len(market_pairs) if market_pairs else None
        return result
    return {stat: {arm: metric([r for r in rows if r["stat"] == stat], arm) for arm in arms} for stat in sorted(STATS)}


def extract(repo, commit, path, root):
    dest = root / path
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("wb") as out:
        subprocess.run(["git", "show", f"{commit}:{path}"], cwd=repo, stdout=out, check=True)
    return dest


def stable_id(value):
    s=str(value or "").strip()
    if s.endswith(".0"):
        s=s[:-2]
    return s if re.fullmatch(r"[1-9][0-9]*",s) else None


def unique_profile_ids(frame):
    """Stable prior IDs for optional replay consumers; no arbitrary duplicates."""
    if not {"player","player_id"} <= set(frame):
        return {}
    rows=frame.to_dict("records")
    names=Counter(norm(r["player"]) for r in rows)
    ids=Counter(stable_id(r["player_id"]) for r in rows)
    return {r["player"]:stable_id(r["player_id"]) for r in rows
            if norm(r["player"]) and names[norm(r["player"])]==1
            and stable_id(r["player_id"]) is not None and ids[stable_id(r["player_id"])]==1}


def run(repo, commit, target, box_path, scores_path=None, *, capture_extension=None):
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Require full immutable commit SHA")
    if target < PROSPECTIVE_FROM:
        raise ValueError("Use dates on or after frozen M2 evidence start")
    repo, box_path = Path(repo).resolve(), Path(box_path).resolve()
    scores_path = Path(scores_path).resolve() if scores_path else box_path.with_name(f"scores_{target.isoformat()}.csv")
    commit_stamp = subprocess.check_output(["git", "show", "-s", "--format=%cI", commit], cwd=repo, text=True).strip()
    d = target.isoformat()
    with tempfile.TemporaryDirectory(prefix="nba-minutes-replay-") as tmp:
        root = Path(tmp)
        forecast = json.loads(extract(repo, commit, f"predictions/pretip_{d}.json", root).read_text())
        generated = forecast.get("generated")
        if forecast.get("date") != d or not stamp(generated) or not stamp(commit_stamp) or stamp(commit_stamp) < stamp(generated):
            raise ValueError("Archive date/commit timing mismatch")
        paths = ["models/props_models.pkl", "models/edge_calibration.json", "data/processed/player_profiles_latest.csv",
                 "data/processed/team_profiles_latest.csv", "data/processed/master_all.csv",
                 f"data/raw/sportsbook_props_{d}.csv", f"data/raw/opportunity_adjustments_{d}.csv"]
        for path in paths:
            extract(repo, commit, path, root)
        for path, expected in ((paths[0], forecast.get("model_artifacts", {}).get("PROP")), (paths[1], forecast.get("calibration_id"))):
            if hashlib.sha256((root/path).read_bytes()).hexdigest() != expected:
                raise ValueError(f"Archive artifact hash mismatch: {path}")
        # Imports read local calibration/model paths relative to the isolated snapshot.
        cwd = Path.cwd()
        try:
            os.chdir(root)
            with contextlib.redirect_stdout(sys.stderr):
                import daily_runner as dr
                with open(paths[0], "rb") as handle:
                    bundle = pickle.load(handle)
                from model_publication import model_family_id
                if model_family_id(paths[0]) != forecast.get("model_families", {}).get("PROP"):
                    raise ValueError("Archive prop model family mismatch")
                trained = date.fromisoformat(bundle["trained_through"])
                if trained >= target:
                    raise ValueError("Model trained on or after target slate")
                dr.load_team_profiles_into_context()
                # Profiles must be strictly prior-only. Never substitute today's profiles.
                for path in paths[2:4]:
                    df = pd.read_csv(path)
                    dates = pd.to_datetime(df["last_game_date"], errors="coerce")
                    if dates.isna().any() or (dates >= pd.Timestamp(target)).any():
                        raise ValueError("Non-prior profile in archived snapshot")
                df = pd.read_csv(paths[-1], keep_default_na=False)
                if (not df.empty and set(df["game_date"].astype(str)) != {d}) or df["player"].duplicated().any():
                    raise ValueError("Ambiguous/wrong-date opportunity adjustments")
                adjustments = {r["player"]: r for r in df.to_dict("records")}
                # Explicitly optional offline consumer; default M2 path unchanged.
                if capture_extension is not None:
                    base_profiles = dict(dr.PLAYER_PROPS)
                    base_profiles.update(dr.load_player_profiles())
                    prior_ids = unique_profile_ids(pd.read_csv(paths[2],dtype=str,keep_default_na=False))
                    base_profiles = {name:{**profile,"archive_player_id":prior_ids.get(name)}
                                     for name,profile in base_profiles.items()}
                games = [g for g in forecast["games"] if pretip(generated, g.get("tip")) and pretip(commit_stamp, g.get("tip"))]
                schedule = dr.attach_schedule_fatigue([{"home": g["home"]["name"], "away": g["away"]["name"], "tip": g["tip"]} for g in games], target)
                posted = dr.load_sportsbook_props(target, schedule)
                captured, excluded = [], Counter()
                for game, sched in zip(games, schedule):
                    home, away = sched["home"], sched["away"]
                    key = f"{away}@{home}"
                    if key not in posted:
                        excluded["MISSING_ARCHIVED_OFFERS"] += 1; continue
                    observed = defaultdict(list)
                    def observer(player, stat, row, features, model, pred, quote):
                        result = capture(player, stat, row, features, model, pred, quote, dr.prop_model_probability)
                        if result is not None:
                            if capture_extension is not None:
                                result = capture_extension(
                                    result, player, row, features, model, quote, dr.prop_model_probability,
                                    base_profiles.get(player["player"]), adjustments.get(player["player"]))
                            observed[(player["player"], stat)].append(result)
                    dr.run_props(home, away, dr.build_context(home, away, target, sched), bundle, posted[key],
                                 opportunity_adjustments=adjustments, availability_ready=bool(forecast.get("injury_feed", {}).get("healthy")),
                                 minutes_replay_observer=observer)
                    archived = defaultdict(list)
                    for p in game.get("props", []):
                        for stat, prop in p.get("props", {}).items():
                            archived[(p["player"], stat)].append((p, prop))
                    for k, originals in archived.items():
                        rs = observed.get(k, [])
                        if len(rs) != 1 or len(originals) != 1:
                            excluded["MISSING_OR_AMBIGUOUS_REPLAY"] += 1; continue
                        if not matches_archive(rs[0], *originals[0]):
                            excluded["V1_PARITY_FAILED"] += 1; continue
                        captured.append({**rs[0], "date": d, "game": f"{away} @ {home}"})
        finally:
            os.chdir(cwd)
    # Only final, uniquely identified games qualify for downstream scoring.
    with scores_path.open(newline="", encoding="utf-8") as handle:
        score_rows = [r for r in csv.DictReader(handle) if r.get("game_date") == d and r.get("game_id")]
    score_counts = Counter(r["game_id"] for r in score_rows)
    final_ids = {r["game_id"] for r in score_rows if score_counts[r["game_id"]] == 1 and truth(r.get("is_final"))}
    with box_path.open(newline="", encoding="utf-8") as handle:
        graded, grading_excluded = grade(captured, (r for r in csv.DictReader(handle) if r.get("game_id") in final_ids), d)
    return {"policy": POLICY, "mode": "ARCHIVED_REPLAY_NOT_LIVE_CAPTURE", "eligible": False,
            "archive_commit": commit, "archive_generated": generated, "date": d,
            "model_artifact": forecast["model_artifacts"]["PROP"], "calibration_id": forecast["calibration_id"],
            "frozen_weight": FROZEN_WEIGHT, "games_examined": len(games), "archive_games": len(forecast["games"]),
            "game_keys": [f"{g['away']['name']} @ {g['home']['name']}" for g in games],
            "archive_prop_rows": sum(len(p.get("props", {})) for g in games for p in g.get("props", [])),
            "parity_matched": len(captured), "graded": len(graded), "replay_exclusions": dict(excluded),
            "grading_exclusions": grading_excluded, "by_stat": summarize(graded),
            "by_subgroup": {"starter": summarize([r for r in graded if r.get("role") == "STARTER"]),
                            "bench": summarize([r for r in graded if r.get("role") == "BENCH"]),
                            "opportunity_up": summarize([r for r in graded if r["archived_adjusted_minutes"] > r["minutes"]["M0"] + .01])},
            "rows": graded,
            "limitations": ["Replay only, never a recorded live M2 forecast; not full rotation coverage.",
                            "Fixed V1 selected quote; no reranking, qualification or simulated bets.",
                            "Usage and historic rate features unchanged; M2 tests minutes alone.",
                            "Parity excludes mismatched rows; report coverage before interpreting accuracy."]}


def paired_mae_interval(rows, control):
    blocks = defaultdict(lambda: [0., 0])
    for r in rows:
        block = blocks[r["date"]]
        block[0] += abs(r["predictions"]["M2"] - r["actual"]) - abs(r["predictions"][control] - r["actual"])
        block[1] += 1
    dates = sorted(blocks)
    if len(dates) < 2:
        return {"dates": len(dates), "status": "INSUFFICIENT_DATES"}
    rng = random.Random(BOOTSTRAP_SEED)
    samples = []
    for _ in range(BOOTSTRAP_DRAWS):
        draw = [blocks[rng.choice(dates)] for _ in dates]
        samples.append(sum(b[0] for b in draw) / sum(b[1] for b in draw))
    samples.sort()
    return {"dates": len(dates), "status": "OK", "mae_diff": sum(b[0] for b in blocks.values()) / len(rows),
            "ci95": [samples[int(.025*len(samples))], samples[int(.975*len(samples))-1]],
            "draws": BOOTSTRAP_DRAWS, "seed": BOOTSTRAP_SEED}


def aggregate_reports(reports):
    """Choose the latest whole archived pretip game; never select rows by outcome."""
    by_game = defaultdict(list)
    for report in reports:
        if report.get("policy") != POLICY or report.get("eligible") is not False or report.get("frozen_weight") != FROZEN_WEIGHT:
            raise ValueError("Unexpected replay policy")
        generated = stamp(report.get("archive_generated"))
        if generated is None or not isinstance(report.get("game_keys"), list):
            raise ValueError("Missing replay provenance")
        for g in report["game_keys"]:
            by_game[(report["date"], g)].append((generated, report))
    all_rows, excluded = [], Counter()
    for (d, g), options in by_game.items():
        latest = max(t for t,_ in options)
        chosen = [report for t,report in options if t == latest]
        if len(chosen) != 1:
            excluded["AMBIGUOUS_LATEST_GAME"] += 1; continue
        all_rows.extend(r for r in chosen[0]["rows"] if r["date"] == d and r["game"] == g)
    # Report sample size and per-stat date block intervals, not a promotion result.
    return {"policy": POLICY, "eligible": False, "mode": "AGGREGATED_ARCHIVED_REPLAY",
            "game_snapshots": len(by_game), "excluded_games": dict(excluded), "graded": len(all_rows),
            "dates": len({r["date"] for r in all_rows}), "by_stat": summarize(all_rows),
            "paired_mae_difference": {stat: {control: paired_mae_interval([r for r in all_rows if r["stat"] == stat], control)
                                              for control in ("M0", "M1")} for stat in sorted(STATS)}}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path, default=ROOT)
    p.add_argument("--commit")
    p.add_argument("--date", type=date.fromisoformat)
    p.add_argument("--results-box", type=Path)
    p.add_argument("--scores", type=Path, help="defaults to dated sibling scores CSV")
    p.add_argument("--aggregate", nargs="+", type=Path, help="combine previously generated replay JSONs")
    a = p.parse_args()
    if a.aggregate:
        if a.commit or a.date or a.results_box or a.scores:
            p.error("--aggregate is a separate mode")
        result = aggregate_reports([json.loads(path.read_text()) for path in a.aggregate])
    else:
        if not (a.commit and a.date and a.results_box):
            p.error("--commit, --date and --results-box are required for replay")
        result = run(a.repo, a.commit, a.date, a.results_box, a.scores)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
