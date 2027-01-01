"""Read-only structural minutes study: M3 (newly absent donors), M5-lite/M5b (team budget)
and M5c (damped two-sided minutes adjustment).

Research only. No V1, calibration, availability, publication, workflow or paid-API changes.
V1's own redistribution code is called unchanged on reconstructed prior-only inputs written
to a temporary directory. See research/MINUTES_STRUCTURAL_STUDY.md for the frozen protocol.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import io
import json
import math
import random
import tempfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from build_player_features import build_profiles
from minutes_calibration import adjusted_rows, box_index, game_key, grade, norm, read_json, stamp
from minutes_v2_study import eligible
from opportunity_redistribution import build_opportunity_adjustments

PROSPECTIVE_FROM = date(2026, 12, 10)
M5B_FROM = date(2026, 12, 11)     # M5b frozen later than M3/M5 (kept for reference; see EVIDENCE_START)
M5C_EARLIEST = date(2026, 12, 12)  # M5c's prospective evidence never starts before this date
M5C_MERGED_ON = date(2026, 12, 9)  # PR #40 merged 2026-12-09T02:05:28Z (Dec 8, 21:05 US Eastern);
                                   # either date gives the same start: Dec 12
EVIDENCE_START = {"M2": "2026-12-09", "M3": "2026-12-10", "M5": "2026-12-10", "M5b": "2026-12-11"}
PAIRWISE = (("M5c", "M5b"), ("M5c", "M2"))  # direct challenger comparisons, beyond M0 and M1
SHRINK_WEIGHT = 0.25          # M2, unchanged from the minutes V2 study
TEAM_BUDGET = 240.0           # regulation team minutes
MAX_MINUTES = 40.0            # V1's individual cap, reused as M5 headroom ceiling
RECENT_DAYS = 14              # V1's recent-rotation window for recipients
PARTICIPATION_GAMES = 10      # team games used for each player's participation rate
REGULATION_MAX = 242.0        # team box minutes above this = overtime game
DEEP_RESERVE_MINUTES = 15.0   # baseline below this = deep reserve
OVER_BUDGET_DAMPING = 0.30    # M5c: share of an over-budget excess that is removed (see protocol)
HISTORY_DAYS = 300            # profile lookback (V1 profiles drop players idle > 240 days)
MODELS = ("M0", "M1", "M2", "M3", "M5", "M5b", "M5c")
BOOTSTRAP_DRAWS = 2000
BOOTSTRAP_SEED = 20261210
LOG_COLUMNS = ["game_id", "game_date", "player", "player_id", "team", "position", "starter",
               "actual_minutes", "usage_actual", "ts_pct_actual", "pts", "reb", "ast", "threes", "pra"]


# ---------------------------------------------------------------- prior-only state

def load_logs(root):
    logs = pd.read_csv(root / "data/processed/player_logs.csv", usecols=LOG_COLUMNS, low_memory=False)
    logs["game_date"] = pd.to_datetime(logs["game_date"], errors="coerce")
    logs["starter"] = logs["starter"].astype(str).str.lower().isin({"true", "1", "yes"})
    logs["actual_minutes"] = pd.to_numeric(logs["actual_minutes"], errors="coerce")
    logs = logs[logs["game_date"].notna() & logs["actual_minutes"].fillna(0).gt(0)].copy()
    logs["key"] = logs["player"].map(norm)
    return logs


def prior_profiles(logs, day):
    """V1's own profile builder, fed only box scores dated before `day`."""
    d = pd.Timestamp(day)
    prior = logs[(logs["game_date"] < d) & (logs["game_date"] >= d - pd.Timedelta(days=HISTORY_DAYS))]
    profiles, _ = build_profiles(prior.drop(columns=["key"]))
    if not profiles.empty:
        profiles["key"] = profiles["player"].map(norm)
    return profiles


class TeamHistory:
    """Team game order and participation, prior to `day` only."""

    def __init__(self, logs, day):
        d = pd.Timestamp(day)
        prior = logs[(logs["game_date"] < d) & (logs["game_date"] >= d - pd.Timedelta(days=HISTORY_DAYS))]
        games = prior[["team", "game_id", "game_date"]].drop_duplicates()
        self.order = {t: g.sort_values(["game_date", "game_id"])["game_id"].tolist()
                      for t, g in games.groupby("team")}
        self.played = set(zip(prior["game_id"], prior["key"]))
        last = {t: g[-1] for t, g in self.order.items() if g}
        self.last_players = {t: set(prior.loc[(prior["team"] == t) & (prior["game_id"] == gid), "key"])
                             for t, gid in last.items()}

    def previous_game_players(self, team):
        return self.last_players.get(team, set())

    def participation(self, team, key):
        games = self.order.get(team, [])[-PARTICIPATION_GAMES:]
        return sum((g, key) in self.played for g in games) / len(games) if games else 0.0


def load_snapshot(path):
    snap = pd.read_csv(path)
    snap["key"] = snap["player"].map(norm)
    return snap


def list_snapshots(root, day):
    """Injury snapshots for `day`, oldest first, as (taken_utc, path).

    Archived scrapes (data/raw/injury_snapshots/<day>/injuries_<UTC write time>.csv.gz) are
    timed by their write time, which is at or after every row's scraped_at. The daily file
    (data/raw/injuries_<day>.csv, overwritten by each scrape) is timed by its single scraped_at.
    """
    found = []
    for path in sorted((root / "data/raw/injury_snapshots" / day).glob("injuries_*.csv.gz")):
        stem = path.name[len("injuries_"):].split(".")[0].split("_")[0]
        try:
            taken = datetime.strptime(stem, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        found.append((taken, path))
    daily = root / "data/raw" / f"injuries_{day}.csv"
    if daily.exists():
        taken = {stamp(x) for x in pd.read_csv(daily, usecols=lambda c: c == "scraped_at")
                 .get("scraped_at", pd.Series(dtype=str)).dropna()}
        if len(taken) == 1 and None not in taken:
            found.append((next(iter(taken)), daily))
    return sorted(found, key=lambda x: (x[0], str(x[1])))


def pick_snapshot(snapshots, generated):
    """Latest snapshot taken at or before the forecast time, or None."""
    usable = [s for s in snapshots if snapshot_usable(s[0], generated)]
    return usable[-1] if usable else None


def snapshot_usable(taken, generated):
    """Leakage guard: an injury snapshot may inform a forecast only if taken at or before it."""
    g = stamp(generated)
    return taken is not None and g is not None and taken <= g


def out_keys(snapshot):
    return set(snapshot.loc[snapshot["severity"].astype(str).str.upper().eq("OUT"), "key"])


# ---------------------------------------------------------------- models

def v1_deltas(profiles, snapshot, day, slate_teams):
    """Run V1's unchanged redistribution on the given inputs; return key -> minutes delta."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        prof_path, inj_path = tmp / "profiles.csv", tmp / "injuries.csv"
        profiles.drop(columns=["key"]).to_csv(prof_path, index=False)
        snapshot.drop(columns=["key"]).to_csv(inj_path, index=False)
        with contextlib.redirect_stdout(io.StringIO()):
            mapping = build_opportunity_adjustments(day, prof_path, inj_path, tmp, set(slate_teams))
    return {norm(p): float(r["adjusted_minutes"]) - float(r["base_minutes"]) for p, r in mapping.items()}


def m3_profiles(profiles, snapshot, history):
    """M3: an OUT player donates only if he played his team's previous game.

    Implemented by aging other OUT players' last_game_date past V1's 10-day donor window,
    so V1 still zeroes them but treats their absence as already in the baselines.
    """
    out = out_keys(snapshot)
    p = profiles.copy()
    stale = [i for i, r in p.iterrows()
             if r["key"] in out and r["key"] not in history.previous_game_players(r["team"])]
    p.loc[stale, "last_game_date"] = "1900-01-01"
    return p


def m5_adds(profiles, out, history, day, team, active_last_game=False):
    """M5-lite: fill only the real room in a 240-minute budget.

    Pool = recent-rotation players of `team` with a baseline who are not OUT (props or not).
    Expected team minutes = sum(baseline * participation over last 10 team games).
    Room = max(0, 240 - expected). Room goes to the pool in proportion to
    participation * headroom (40 - baseline), capped at headroom. Never subtracts minutes.

    M5b (`active_last_game=True`): a pool player who played the team's previous game counts
    as fully active (participation 1), because his earlier missed games, e.g. an injury he
    has returned from, do not lower his chance of playing tonight. Everything else is M5.
    """
    d = pd.Timestamp(day)
    pool = profiles[(profiles["team"] == team) & ~profiles["key"].isin(out)
                    & pd.to_numeric(profiles["projected_minutes"], errors="coerce").notna()]
    pool = pool[(d - pd.to_datetime(pool["last_game_date"])).dt.days.between(0, RECENT_DAYS)]
    base = {r["key"]: float(r["projected_minutes"]) for _, r in pool.iterrows()}
    last = history.previous_game_players(team) if active_last_game else set()
    part = {k: 1.0 if k in last else history.participation(team, k) for k in base}
    expected = sum(base[k] * part[k] for k in base)
    room = max(0.0, TEAM_BUDGET - expected)
    weight = {k: part[k] * max(0.0, MAX_MINUTES - base[k]) for k in base}
    total = sum(weight.values())
    adds = {k: min(room * weight[k] / total, max(0.0, MAX_MINUTES - base[k])) if total > 0 else 0.0
            for k in base}
    return adds, {"pool": len(base), "expected": expected, "room": room}


def m5c_evidence_start(merged_on=None):
    """M5c's first prospective date: Dec 12 or the day after the merge, whichever is later.

    None while the merge date is unknown: M5c is then not reported prospectively at all.
    """
    if merged_on is None:
        return None
    return max(M5C_EARLIEST, merged_on + timedelta(days=1))


def evidence_starts(merged_on=None):
    """Every challenger's prospective evidence start (ISO date, or None if not yet active)."""
    start = m5c_evidence_start(merged_on)
    return {**EVIDENCE_START, "M5c": start.isoformat() if start else None}


def m5c_deltas(profiles, out, history, team):
    """M5c, damped two-sided minutes adjustment (not a hard 240-minute budget).

    It moves minutes toward a 240-minute regulation team budget in both directions, but
    deliberately does not enforce it: allocations are weighted by availability, capped per
    player, and only 30% of an over-budget excess is removed. The summary reports how far
    from 240 the result stays.

    Rotation = the team's players with a baseline, not OUT, who played at least one of the
    team's last 10 games (a team-game window, so deep reserves count and calendar gaps don't).
    Availability p = 1 if he played the team's previous game (as M5b), else his share of those
    10 games. Expected = sum(p * baseline). Gap = 240 - expected.
    Both directions use the same elasticity weight, p * headroom (40 - baseline): low-minute
    players absorb most changes, starters little (as in outside with/without studies).
      gap > 0: as M5b, capped at headroom.
      gap < 0: only OVER_BUDGET_DAMPING (30%) of the excess is removed, capped at the
               baseline so nobody goes below zero. Most of an excess is phantom: it comes
               from rotation players who unexpectedly don't play, not from the ones who do playing
               less. Hindsight diagnostic (research/minutes_budget_gap_check.py), Oct 27-Dec 7:
               on the alternate dates used to choose the constant (290 team-games) real slack
               was 0.88x a positive gap and 0.30x a negative one; on every date (576 team-games)
               0.92x and 0.28x. The 0.30 constant was fitted on retrospective data.
    Returns key -> minutes delta (positive or negative) and a budget summary:
      before / after: availability-weighted team minutes, sum(p * baseline) and
                      sum(p * (baseline + delta));
      residual: after - 240 (what the adjustment leaves undone, by design or by caps);
      requested: the signed minutes the rule asks to move (gap, or 30% of an excess);
      applied: the signed sum of deltas actually given;
      unallocated: abs(requested) - abs(applied), minutes held back by individual caps.
    """
    games = history.order.get(team, [])[-PARTICIPATION_GAMES:]
    last = history.previous_game_players(team)
    pool = profiles[(profiles["team"] == team) & ~profiles["key"].isin(out)]
    base = {}
    for _, r in pool.iterrows():
        b = pd.to_numeric(r["projected_minutes"], errors="coerce")
        if pd.notna(b) and any((g, r["key"]) in history.played for g in games):
            base[r["key"]] = float(b)
    part = {k: 1.0 if k in last else history.participation(team, k) for k in base}
    expected = sum(base[k] * part[k] for k in base)
    gap = TEAM_BUDGET - expected
    weight = {k: part[k] * max(0.0, MAX_MINUTES - base[k]) for k in base}
    caps = {k: max(0.0, MAX_MINUTES - base[k]) for k in base} if gap >= 0 else dict(base)
    total = sum(weight.values())
    sign, move = (1.0, gap) if gap >= 0 else (-1.0, -gap * OVER_BUDGET_DAMPING)
    deltas = {k: sign * min(move * weight[k] / total, caps[k]) if total > 0 else 0.0 for k in base}
    applied = sum(deltas.values())
    after = sum(part[k] * (base[k] + deltas[k]) for k in base)
    return deltas, {"pool": len(base), "expected": expected, "gap": gap, "before": expected,
                    "after": after, "residual": after - TEAM_BUDGET, "requested": sign * move,
                    "applied": applied, "unallocated": max(0.0, move - abs(applied))}


def budget_summary(rows):
    """Aggregate M5c budget summaries (one per team and injury snapshot)."""
    n = len(rows)
    if not n:
        return {"team_states": 0}
    mean = lambda k: sum(r[k] for r in rows) / n
    return {"team_states": n, "mean_before": mean("before"), "mean_after": mean("after"),
            "mean_residual": mean("residual"),
            "mean_abs_residual": sum(abs(r["residual"]) for r in rows) / n,
            "share_under_budget_after": sum(r["residual"] < 0 for r in rows) / n,
            "share_over_budget_after": sum(r["residual"] > 0 for r in rows) / n,
            "mean_requested": mean("requested"), "mean_applied": mean("applied"),
            "total_unallocated": sum(r["unallocated"] for r in rows),
            "share_with_unallocated": sum(r["unallocated"] > 1e-9 for r in rows) / n}


# ---------------------------------------------------------------- evaluation

def metrics(rows, model):
    errors = [r[model] - r["actual"] for r in rows]
    n = len(errors)
    if not n:
        return {"n": 0}
    return {"n": n, "mae": sum(map(abs, errors)) / n, "rmse": math.sqrt(sum(e * e for e in errors) / n),
            "bias": sum(errors) / n, "within_3": sum(abs(e) <= 3 for e in errors) / n,
            "within_5": sum(abs(e) <= 5 for e in errors) / n}


def date_bootstrap(rows, candidate, control, draws=BOOTSTRAP_DRAWS, seed=BOOTSTRAP_SEED):
    """Paired MAE difference (candidate - control), resampling whole slate dates."""
    blocks = defaultdict(lambda: [0.0, 0])
    for r in rows:
        b = blocks[r["date"]]
        b[0] += abs(r[candidate] - r["actual"]) - abs(r[control] - r["actual"])
        b[1] += 1
    dates = sorted(blocks)
    out = {"candidate": candidate, "control": control, "dates": len(dates), "n": len(rows)}
    if len(dates) < 2:
        return {**out, "status": "INSUFFICIENT_DATES"}
    rng = random.Random(seed)
    stats = sorted(sum(blocks[d][0] for d in picks) / sum(blocks[d][1] for d in picks)
                   for picks in ([rng.choice(dates) for _ in dates] for _ in range(draws)))
    return {**out, "status": "OK", "mae_diff": sum(b[0] for b in blocks.values()) / len(rows),
            "ci95": [stats[int(.025 * draws)], stats[int(.975 * draws) - 1]],
            "share_candidate_better": sum(s < 0 for s in stats) / draws}


def group_rows(rows):
    return {"all": rows,
            "starter": [r for r in rows if r["role"] == "STARTER"],
            "bench_or_mixed": [r for r in rows if r["role"] in {"BENCH", "MIXED"}],
            "deep_reserve": [r for r in rows if r["M0"] < DEEP_RESERVE_MINUTES],
            "new_absence_team": [r for r in rows if r["situation"] == "NEW_ABSENCE"],
            "prolonged_absence_only": [r for r in rows if r["situation"] == "PROLONGED_ONLY"],
            "no_absence_team": [r for r in rows if r["situation"] == "NO_ABSENCE"]}


def report(rows, models=MODELS):
    out = {}
    for name, g in group_rows(rows).items():
        out[name] = {"metrics": {m: metrics(g, m) for m in models},
                     "vs_M0": {m: date_bootstrap(g, m, "M0") for m in models if m != "M0"},
                     "vs_M1": {m: date_bootstrap(g, m, "M1") for m in models if m not in {"M0", "M1"}},
                     "pairwise": {f"{a}_vs_{b}": date_bootstrap(g, a, b)
                                  for a, b in PAIRWISE if a in models and b in models}}
    return out


def situation(team, out, profiles, history):
    on_team = set(profiles.loc[profiles["team"] == team, "key"]) & out
    if on_team & history.previous_game_players(team):
        return "NEW_ABSENCE"
    return "PROLONGED_ONLY" if on_team else "NO_ABSENCE"


def team_totals(box_rows):
    totals = defaultdict(float)
    for r in box_rows:
        try:
            totals[(r["game_id"], r.get("team_abbr"))] += float(r.get("minutes") or 0)
        except ValueError:
            pass
    return totals


def evaluate_date(day, root, logs):
    ds = day.isoformat()
    box_path = root / "data/raw" / f"result_player_box_{ds}.csv"
    ex_path = root / "data/tracking/execution_daily" / f"{ds}.json"
    cov = {"date": ds}
    if not box_path.exists() or not ex_path.exists():
        return {**cov, "status": "MISSING_INPUT"}, [], []
    snapshots = list_snapshots(root, ds)
    if not snapshots:
        return {**cov, "status": "NO_INJURY_SNAPSHOT"}, [], []

    raw = read_json(ex_path).get("rows", [])
    with box_path.open(newline="", encoding="utf-8") as f:
        box_rows = list(csv.DictReader(f))
    actuals = box_index(box_rows, ds)
    totals = team_totals(box_rows)
    slate = {t for r in raw if r.get("date") == ds and r.get("game") for t in r["game"].split(" @ ")}
    profiles = prior_profiles(logs, ds)
    history = TeamHistory(logs, ds)
    team_of = dict(zip(profiles["key"], profiles["team"]))
    base_r = dict(zip(profiles["key"], pd.to_numeric(profiles["projected_minutes"], errors="coerce")))
    states = {}

    def state(snap):
        """Model adjustments given one injury snapshot (computed once per snapshot)."""
        if snap[1] not in states:
            frame = load_snapshot(snap[1])
            out = out_keys(frame)
            m5 = {t: m5_adds(profiles, out, history, ds, t) for t in slate}
            m5b = {t: m5_adds(profiles, out, history, ds, t, active_last_game=True) for t in slate}
            m5c = {t: m5c_deltas(profiles, out, history, t) for t in slate}
            states[snap[1]] = {
                "taken": snap[0], "out": out, "d1": v1_deltas(profiles, frame, ds, slate),
                "d3": v1_deltas(m3_profiles(profiles, frame, history), frame, ds, slate), "m5": m5, "m5b": m5b, "m5c": m5c,
                "sit": {t: situation(t, out, profiles, history) for t in slate}}
        return states[snap[1]]

    def build(st, key, base, v1, actual, role, tag):
        team = team_of.get(key)
        return {"date": ds, "player": key, "team": team, "role": role, "actual": actual, "set": tag,
                "situation": st["sit"].get(team, "UNKNOWN"), "snapshot_utc": st["taken"].isoformat(),
                "M0": base, "M1": v1, "M2": base + SHRINK_WEIGHT * (v1 - base),
                "M3": base + st["d3"].get(key, 0.0), "M5": base + st["m5"][team][0].get(key, 0.0),
                "M5b": base + st["m5b"][team][0].get(key, 0.0),
                "M5c": max(0.0, base + st["m5c"][team][0].get(key, 0.0)),
                "M1r": base + st["d1"].get(key, 0.0)}

    # Primary: the archived, matched prop sample (identical to the minutes V2 study rows).
    prop, excl = [], defaultdict(int)
    by_game_ref = defaultdict(list)
    for r in eligible(grade(adjusted_rows(raw, ds), actuals, ds)):
        key = norm(r["player"])
        by_game_ref[norm(r["game"])].append(stamp(r["generated"]))
        box = actuals.get(game_key(r["game"], r["player"]))
        snap = pick_snapshot(snapshots, r["generated"])
        if snap is None:
            excl["SNAPSHOT_AFTER_PREDICTION"] += 1
            continue
        st = state(snap)
        if team_of.get(key) not in slate:
            excl["NO_PRIOR_PROFILE_ON_SLATE_TEAM"] += 1
            continue
        if key in st["out"]:
            excl["LISTED_OUT_BUT_PLAYED"] += 1
            continue
        row = build(st, key, r["base"], r["projected"], r["actual"], r.get("role"), "PROP")
        row["overtime"] = totals.get((box["game_id"], box.get("team_abbr")), 0) > REGULATION_MAX
        row["recon_base"] = base_r.get(key)
        row["forecast_utc"] = stamp(r["generated"]).isoformat()
        prop.append(row)

    # Secondary: every player who played, including players without props, using the latest
    # snapshot taken before that game's latest archived pre-tip prediction. Reconstructed bases.
    full = []
    for (game_n, player_n), box in actuals.items():
        if box is None or not by_game_ref.get(game_n):
            continue
        snap = pick_snapshot(snapshots, max(by_game_ref[game_n]).isoformat())
        if snap is None:
            continue
        st = state(snap)
        try:
            actual = float(box.get("minutes") or 0)
        except ValueError:
            continue
        if actual <= 0 or str(box.get("did_not_play")).lower() == "true":
            continue
        key = player_n
        base = base_r.get(key)
        if base is None or pd.isna(base) or team_of.get(key) not in slate or key in st["out"]:
            continue
        prof = profiles[profiles["key"] == key].iloc[0]
        v1 = base + st["d1"].get(key, 0.0)
        row = build(st, key, float(base), v1, actual, prof["projected_role"], "FULL")
        row["overtime"] = totals.get((box["game_id"], box.get("team_abbr")), 0) > REGULATION_MAX
        row["forecast_utc"] = max(by_game_ref[game_n]).isoformat()
        full.append(row)

    cov["m5c_budget"] = [dict(v, date=ds, team=t, snapshot_utc=st["taken"].isoformat())
                         for st in states.values() for t, (_, v) in st["m5c"].items()]
    cov.update({"status": "GRADED" if prop or full else "NO_ELIGIBLE_ROWS",
                "snapshots_available": len(snapshots),
                "snapshots_used": sorted(v["taken"].isoformat() for v in states.values()),
                "prop_rows": len(prop), "full_rows": len(full),
                "excluded": dict(excl), "overtime_prop_rows": sum(r["overtime"] for r in prop)})
    return cov, prop, full


def fidelity(rows):
    """How closely reconstruction reproduces archived V1 (base and redistribution delta)."""
    pairs = [(r["recon_base"], r["M0"]) for r in rows if r.get("recon_base") is not None
             and not pd.isna(r["recon_base"])]
    deltas = [(r["M1r"] - r["M0"], r["M1"] - r["M0"]) for r in rows]
    mean_abs = lambda xs: sum(abs(a - b) for a, b in xs) / len(xs) if xs else None
    return {"base_mae_recon_vs_archived": mean_abs(pairs), "base_pairs": len(pairs),
            "delta_mae_recon_vs_archived": mean_abs(deltas),
            "delta_mean_recon": sum(a for a, _ in deltas) / len(deltas) if deltas else None,
            "delta_mean_archived": sum(b for _, b in deltas) / len(deltas) if deltas else None}


def run(start, end, root=Path("."), m5c_merged_on=M5C_MERGED_ON):
    if end < start or (end - start).days > 119:
        raise ValueError("Require an ordered range of at most 120 calendar days")
    if start < PROSPECTIVE_FROM <= end:
        raise ValueError("Do not mix retrospective and prospective dates")
    logs = load_logs(root)
    coverage, prop, full, budget = [], [], [], []
    for i in range((end - start).days + 1):
        cov, p, f = evaluate_date(start + timedelta(days=i), root, logs)
        budget.extend(cov.pop("m5c_budget", []))
        coverage.append(cov)
        prop.extend(p)
        full.extend(f)
    reg = [r for r in prop if not r["overtime"]]
    prospective = start >= PROSPECTIVE_FROM
    # Each challenger is reported prospectively only from its own evidence start; M5c not at
    # all until its merge date is recorded.
    starts = evidence_starts(m5c_merged_on)
    active = lambda m: m not in starts or (starts[m] is not None and start >= date.fromisoformat(starts[m]))
    models = MODELS if not prospective else tuple(m for m in MODELS if active(m))
    return {"policy": "READ_ONLY_RESEARCH_NO_LIVE_CHANGES",
            "period": "PROSPECTIVE" if prospective else "RETROSPECTIVE",
            "models_reported": list(models), "model_evidence_start": starts,
            "start": start.isoformat(), "end": end.isoformat(), "models": {
                "M0": "archived baseline", "M1": "archived V1", "M2": "baseline + .25 x V1 delta",
                "M3": "baseline + V1 code with donors limited to players in team's previous game",
                "M5": "baseline + share of real room in a 240-minute team budget",
                "M5b": "M5 with players from the team's previous game counted as fully active",
                "M5c": "damped two-sided minutes adjustment toward a 240-minute budget (not enforced)"},
            "coverage": coverage, "fidelity": fidelity(prop),
            "m5c_budget": budget_summary(budget) if "M5c" in models else None,
            "primary_props_regulation": report(reg, models),
            "props_m1_reconstructed_check": report(reg, ("M0", "M1", "M1r", "M3")).get("all"),
            "props_overtime": {m: metrics([r for r in prop if r["overtime"]], m) for m in models},
            "secondary_full_rotation_regulation": report(
                [dict(r, M1=r["M1r"]) for r in full if not r["overtime"]], models),
            "limitations": [
                "Each row uses the latest injury snapshot taken at or before its forecast; rows with none are excluded.",
                "M3 and M5 deltas come from reconstructed prior-only profiles; M0/M1/M2 are archived.",
                "M5 and M5b never subtract minutes; M5c can. All ignore QUESTIONABLE/DOUBTFUL uncertainty.",
                "Retrospective dates informed the design; they are exploratory, not confirmation.",
                "Actual minutes are used only to grade fixed forecasts."]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", required=True, type=date.fromisoformat)
    p.add_argument("--end", required=True, type=date.fromisoformat)
    p.add_argument("--root", type=Path, default=Path("."))
    a = p.parse_args()
    print(json.dumps(run(a.start, a.end, a.root), indent=2, allow_nan=False, default=str))


if __name__ == "__main__":
    main()
