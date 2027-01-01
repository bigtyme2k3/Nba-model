"""Offline registry -> existing minutes redistribution comparison.

No new allocator; no inference of verified availability or production writes.
Historical candidate arm is retrospective only, even with matching profile IDs.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import opportunity_redistribution as redistribution
from build_player_features import build_profiles
from minutes_calibration import pretip
from minutes_structural_study import HISTORY_DAYS, LOG_COLUMNS, SHRINK_WEIGHT
from player_registry import (CURRENT, HOOPR, EVIDENCE, RegistryError, athlete_id,
                             day, load_csv, name_key, stamp, team, v)
from registry_shadow_refresh import (digest, inspect_bundle, load_injuries,
                                     run_daily, slate_teams)

ALLOWED_STATUS = {"OUT", "DOUBTFUL", "QUESTIONABLE", "PROBABLE", "AVAILABLE"}


def pid(value):
    if pd.isna(value):
        return None
    s = str(value).strip()
    if s.endswith(".0"):
        s = s[:-2]
    try:
        return athlete_id(s)
    except RegistryError:
        return None


def num(value):
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def read_logs(path):
    logs = pd.read_csv(path, usecols=LOG_COLUMNS, dtype={"player_id": str, "game_id": str})
    logs["game_date"] = pd.to_datetime(logs["game_date"], errors="coerce")
    logs["starter"] = logs["starter"].astype(str).str.lower().isin({"true", "1", "yes"})
    logs["actual_minutes"] = pd.to_numeric(logs["actual_minutes"], errors="coerce")
    return logs[logs.game_date.notna() & logs.actual_minutes.gt(0)].copy()


def profiles_before(logs, slate):
    cutoff = pd.Timestamp(slate)
    prior = logs[(logs.game_date < cutoff) & (logs.game_date >= cutoff - pd.Timedelta(days=HISTORY_DAYS))]
    profiles, _ = build_profiles(prior)
    if not profiles.empty:
        id_count = prior.assign(_name=prior.player.map(lambda n: name_key(str(n))),
                                _id=prior.player_id.map(pid)).groupby("_name")._id.nunique()
        profiles["prior_name_id_count"] = profiles.player.map(lambda n: id_count.get(name_key(str(n)), 0))
    return profiles


def safe_team(value):
    try:
        return team(str(value))
    except RegistryError:
        return None


def prepare_guard(profiles, report, slate, expected, fresh_listings=()):
    """Use unique registry ID + team + prior profile, not arbitrary name fallback.

    Block teams with ambiguous relevant profiles/injury rows rather than drop an
    unresolved OUT then allow that player to receive minutes. Identical duplicate
    statuses collapse; conflicts block. Unassigned rows are reported separately.
    """
    records = profiles.to_dict("records")
    by_name, by_id, by_v1 = defaultdict(list), defaultdict(list), defaultdict(list)
    blocked = defaultdict(set)
    relevant = defaultdict(set)
    candidate_rows = defaultdict(list)
    decisions = Counter()
    reg = report["registry_audit"]["registry"]
    expected = set(expected)
    fresh_pairs = {(v(r, "team"), v(r, "player_id"), name_key(v(r, "player"))) for r in fresh_listings}
    for p in records:
        p["_team"] = safe_team(p["team"])
        p["_id"] = pid(p["player_id"])
        p["_name"] = name_key(str(p["player"]))
        by_name[p["_name"]].append(p)
        by_id[p["_id"]].append(p)
        by_v1[redistribution.norm(p["player"])].append(p)

    def block(teams, reason):
        for t in set(teams) & expected:
            blocked[t].add(reason)

    def profile_ok(p):
        ident = reg.get(p["_name"], {})
        try:
            prior_date = day(str(p["last_game_date"]))
            box_date = day(ident.get("latest_box_date"))
        except RegistryError:
            return False
        return (p["_id"] is not None and p.get("prior_name_id_count", 1) == 1 and len(by_id[p["_id"]]) == 1
                and len(by_name[p["_name"]]) == 1 and len(by_v1[redistribution.norm(p["player"])]) == 1
                and ident.get("player_id") == p["_id"] and ident.get("team_candidate") == p["_team"]
                and prior_date <= box_date < slate and num(p["projected_minutes"]) is not None
                and 0 <= num(p["projected_minutes"]) <= 42)

    for p in records:
        t = p["_team"]
        if t not in expected:
            continue
        try:
            prior_date = day(str(p["last_game_date"]))
        except RegistryError:
            block([t], "INVALID_PROFILE_DATE")
            continue
        if prior_date >= slate:
            block([t], "NON_PRIOR_PROFILE")
            continue
        # Every possible V1 recipient must have unambiguous registry identity.
        base = num(p["projected_minutes"])
        if base is None:
            base = num(p.get("mpg"))
        if (slate - prior_date).days <= 14 and base is not None and base >= 8:
            relevant[t].add((t, p["_id"], p["_name"]))
            if not profile_ok(p):
                block([t], "RECIPIENT_PROFILE_IDENTITY_CONFLICT")

    for enriched in report["registry_audit"]["enriched_injury_rows"]:
        r, ident = enriched["original"], enriched["identity"]
        key = name_key(v(r, "player"))
        rid, rt = ident.get("player_id"), ident.get("team_candidate")
        named, ids = by_name.get(key, []), by_id.get(rid, []) if rid else []
        touched = {p["_team"] for p in named + ids} | {rt, safe_team(v(r, "team"))}
        if not named and not ids:
            decisions["NO_MINUTES_PROFILE" if rid and rt else "UNASSIGNED_NO_PROFILE"] += 1
            continue
        if not (touched & expected):
            decisions["OFF_SLATE_PROFILE"] += 1
            continue
        p = ids[0] if len(ids) == 1 else None
        if (p is None or (named and (len(named) != 1 or named[0] is not p))
                or rt != p["_team"] or not profile_ok(p)):
            block(touched, "INJURY_PROFILE_IDENTITY_CONFLICT")
            decisions["INJURY_PROFILE_IDENTITY_CONFLICT"] += 1
            continue
        t = p["_team"]
        if t not in expected:
            decisions["OFF_SLATE_PROFILE"] += 1
            continue
        severity = v(r, "severity").upper()
        out_flag = v(r, "is_out").lower()
        if (severity not in ALLOWED_STATUS or (out_flag and out_flag not in {"true", "false", "1", "0"})
                or (out_flag and (out_flag in {"true", "1"}) != (severity == "OUT"))):
            block([t], "INVALID_OR_CONFLICTING_STATUS")
            decisions["INVALID_OR_CONFLICTING_STATUS"] += 1
            continue
        relevant[t].add((t, p["_id"], p["_name"]))
        candidate_rows[t].append({**r, "player": p["player"], "player_id": p["_id"], "team": t,
                                  "severity": severity})
        decisions["HISTORICAL_PROFILE_MATCH"] += 1

    unique = defaultdict(list)
    for t, rows in candidate_rows.items():
        grouped = defaultdict(list)
        for r in rows:
            grouped[r["player_id"]].append(r)
        for rs in grouped.values():
            if len({r["severity"] for r in rs}) > 1:
                block([t], "DUPLICATE_STATUS_CONFLICT")
                decisions["DUPLICATE_STATUS_CONFLICT"] += len(rs)
                continue
            decisions["DUPLICATE_STATUS_COLLAPSED"] += len(rs) - 1
            unique[t].append(rs[0])

    # No verified current memberships: even a fresh-declared match is advisory.
    team_state = {}
    for t in sorted(expected):
        if not relevant[t]:
            block([t], "NO_RELEVANT_PROFILES")
        fresh = (report["roster_snapshot"]["team_states"][t]["status"] == "FRESH_DECLARED"
                 and bool(relevant[t]) and relevant[t] <= fresh_pairs)
        team_state[t] = {"guard_status": "BLOCKED" if blocked[t] else "HISTORICAL_REPLAY_ONLY",
                         "blocking_reasons": sorted(blocked[t]), "matched_injury_rows": len(unique[t]),
                         "matched_out_rows": sum(r["severity"] == "OUT" for r in unique[t]),
                         "relevant_profile_count": len(relevant[t]),
                         "all_relevant_profiles_in_fresh_listing": fresh,
                         "fresh_profile_listing_coverage_complete": fresh and not blocked[t],
                         "membership_verified": False}
    return unique, team_state, dict(decisions)


def replay(profiles, injuries, slate, expected):
    """Invoke existing V1 allocator unchanged, only with ephemeral files."""
    if not expected or profiles.empty:
        return {}
    with tempfile.TemporaryDirectory(prefix="registry-minutes-") as td:
        d = Path(td)
        profile_path, injury_path = d / "profiles.csv", d / "injuries.csv"
        profiles.to_csv(profile_path, index=False)
        # An empty feed must still have a header.
        pd.DataFrame(injuries, columns=sorted(set().union(*(r.keys() for r in injuries))
                                             | {"player", "team", "severity"})).to_csv(injury_path, index=False)
        with contextlib.redirect_stdout(io.StringIO()), patch.object(redistribution, "INJURY_STATUS_PATH", d / "absent.json"):
            return redistribution.build_opportunity_adjustments(
                str(slate), profile_path, injury_path, d, set(expected))


def paired_minutes(profiles, logs, forecast, slate, control, guarded, eligible):
    """Same pre-tip forecast player cohort + same ID/team positive-minutes finals.
    Post-tip games, unmatched identities and ambiguous/missing boxes aren't zeros.
    """
    pregame = {}
    generated = forecast.get("generated")
    for g in forecast["games"]:
        if not pretip(generated, g.get("tip")):
            continue
        a, h = team(g["away"]["name"]), team(g["home"]["name"])
        for p in g.get("props", []):
            t, n = safe_team(p.get("team")), name_key(str(p.get("player", "")))
            if t not in {a, h} or t not in eligible or num(p.get("proj_min")) is None:
                continue
            k = (t, n)
            pregame[k] = (a, h, p) if k not in pregame else None
    actual = logs[logs.game_date == pd.Timestamp(slate)]
    matchups = {}
    for gid, g in actual.groupby("game_id"):
        sides = set(g.team)
        durations = []
        for _, side in g.groupby("team"):
            total = side.actual_minutes.sum()
            mins = side.actual_minutes
            ids = side.player_id.map(pid)
            duration = next((240 + 25*j for j in range(6) if abs(total-(240+25*j)) <= 4), None)
            if (len(side) < 5 or ids.isna().any() or ids.duplicated().any() or duration is None
                    or not mins.between(0, 48+5*((duration-240)//25)).all()):
                break
            durations.append(duration)
        if len(sides) == 2 and len(durations) == 2 and durations[0] == durations[1]:
            matchups[gid] = sides
    rows, skips = [], Counter()
    index = defaultdict(list)
    for p in profiles.to_dict("records"):
        index[(safe_team(p["team"]), name_key(str(p["player"])))].append(p)
    for k, f in pregame.items():
        ps = index[k]
        if f is None or len(ps) != 1 or pid(ps[0]["player_id"]) is None:
            skips["AMBIGUOUS_FORECAST_OR_PROFILE"] += 1
            continue
        p = ps[0]
        a, h, fp = f
        t, ident = k[0], pid(p["player_id"])
        games = [gid for gid, ts in matchups.items() if ts == {a, h}]
        if len(games) != 1:
            skips["MISSING_OR_AMBIGUOUS_GAME"] += 1
            continue
        boxes = actual[(actual.game_id == games[0]) & (actual.team == t)
                       & (actual.player_id.map(pid) == ident)]
        if len(boxes) != 1:
            skips["NO_UNIQUE_POSITIVE_MINUTES_BOX"] += 1
            continue
        observed, base = num(boxes.iloc[0].actual_minutes), num(p["projected_minutes"])
        c = num(control.get(p["player"], {}).get("adjusted_minutes", base))
        z = num(guarded.get(p["player"], {}).get("adjusted_minutes", base))
        if None in (observed, base, c, z):
            skips["MISSING_NUMERIC_VALUE"] += 1
            continue
        rows.append({"team": t, "player": p["player"], "player_id": ident,
                     "actual": observed, "base": base, "control": c, "guarded": z,
                     "m2_style_guarded": base + SHRINK_WEIGHT * (z-base),
                     "archived_projected": num(fp.get("proj_min"))})
    def metrics(rs):
        return {"n": len(rs), **{k + "_mae": round(sum(abs(r[k]-r["actual"]) for r in rs)/len(rs), 4)
                                 if rs else None for k in ("base", "control", "guarded", "m2_style_guarded")},
                "changed": sum(abs(r["control"]-r["guarded"]) > 0.01 for r in rs)}
    return {"paired": metrics(rows), "changed_only": metrics([r for r in rows if abs(r["control"]-r["guarded"]) > .01]),
            "skips": dict(skips), "rows": rows}


def evaluate(current, hoopr, evidence, injuries, logs, forecast, slate, as_of, bundle=None):
    if not all("severity" in r for r in injuries):
        raise RegistryError("Injury status column required")
    expected = slate_teams(forecast, slate, as_of)
    if not expected:
        raise RegistryError("No slate games")
    report = run_daily(current, hoopr, evidence, injuries, slate, as_of, expected, bundle=bundle)
    listings, *_ = inspect_bundle(bundle, slate, as_of)
    profiles = profiles_before(logs, slate)
    if profiles.empty:
        raise RegistryError("No prior player profiles")
    unique, states, decisions = prepare_guard(profiles, report, slate, expected, listings)
    eligible = {t for t, s in states.items() if s["guard_status"] != "BLOCKED"}
    control = replay(profiles, injuries, slate, expected)
    guarded = replay(profiles, [r for t in sorted(eligible) for r in unique[t]], slate, eligible)
    control_donors = {name_key(n) for r in control.values() for n in r.get("vacancy_sources", "").split("|") if n}
    guarded_donors = {name_key(n) for r in guarded.values() for n in r.get("vacancy_sources", "").split("|") if n}
    return {"schema": "registry_minutes_shadow_v1", "slate_date": str(slate),
            "as_of": as_of.isoformat(), "mode": "RETROSPECTIVE_HISTORICAL_CANDIDATE_ONLY",
            "model_override": False, "membership_verified": False, "availability_verified": False,
            "roster_fresh_declared_teams": report["roster_snapshot"]["teams_fresh_declared"],
            "team_states": states, "injury_decisions": decisions, "eligible_teams": len(eligible),
            "blocked_teams": len(expected-eligible),
            "fresh_profile_listing_coverage_complete_teams": sum(s["fresh_profile_listing_coverage_complete"] for s in states.values()),
            "control_donor_count": len(control_donors), "guarded_donor_count": len(guarded_donors),
            "control_minutes_received_all_slate": round(sum(r["minutes_received"] for r in control.values()), 3),
            "control_minutes_received_eligible_teams": round(sum(r["minutes_received"] for r in control.values()
                                                                 if r["team"] in eligible), 3),
            "guarded_minutes_received": round(sum(r["minutes_received"] for r in guarded.values()), 3),
            "m2_style_weight": SHRINK_WEIGHT,
            "comparison": paired_minutes(profiles, logs, forecast, slate, control, guarded, eligible)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for flag in ("current-box", "injury-snapshot", "player-logs", "forecast"):
        p.add_argument("--"+flag, type=Path, required=True)
    p.add_argument("--hoopr-box", type=Path, action="append", default=[])
    p.add_argument("--roster-bundle", type=Path)
    p.add_argument("--evidence", type=Path)
    args = p.parse_args()
    try:
        forecast = json.loads(args.forecast.read_bytes())
        slate, as_of = day(forecast["date"]), stamp(forecast["generated"])
        injuries, im = load_injuries(args.injury_snapshot, as_of)
        if im["capture_kind"] != "IMMUTABLE_FILENAME_BOUND":
            raise RegistryError("Require immutable injury archive")
        current, ch = load_csv(args.current_box, CURRENT)
        hoopr, oh = [], []
        for path in args.hoopr_box:
            rows, h = load_csv(path, HOOPR)
            hoopr.extend(rows)
            oh.append(h)
        evidence, eh = load_csv(args.evidence, EVIDENCE) if args.evidence else ([], None)
        bundle = json.loads(args.roster_bundle.read_bytes()) if args.roster_bundle else None
        result = evaluate(current, hoopr, evidence, injuries, read_logs(args.player_logs),
                          forecast, slate, as_of, bundle)
        result["injury_snapshot"] = im
        result["input_hashes"] = {"current": ch, "hoopr": oh, "evidence": eh,
                                  "forecast": digest(args.forecast.read_bytes()),
                                  "player_logs": digest(args.player_logs.read_bytes()),
                                  "roster_bundle": digest(args.roster_bundle.read_bytes()) if args.roster_bundle else None}
    except (RegistryError, OSError, ValueError, KeyError, TypeError) as exc:
        p.exit(2, f"Registry minutes shadow rejected: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
