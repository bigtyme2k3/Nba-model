"""Read-only retrospective participation audit. No model, collector or publication calls."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from minutes_calibration import norm, number, stamp
from teams import TEAM_ABBR

TEAMS = {norm(name): name for name in TEAM_ABBR}
TEAM_CODES = {code: name for name, code in TEAM_ABBR.items()}
STATUS = {"OUT", "DOUBTFUL", "QUESTIONABLE", "PROBABLE", "AVAILABLE", "DAY_TO_DAY"}
WINDOWS = (45, 15)
MAX_AGE = timedelta(hours=2)
ET = ZoneInfo("America/New_York")


def team(value, *, codes=False):
    raw = str(value or "").strip()
    return TEAMS.get(norm(raw)) or (TEAM_CODES.get(raw.upper()) if codes else None)


def read_csv(path):
    if not path.exists():
        return []
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def read_json(path):
    return json.loads(path.read_text()) if path.exists() else {}


def pair(game):
    names = str(game or "").split(" @ ")
    if len(names) != 2:
        return None
    a, b = map(team, names)
    return (a, b) if a and b and a != b else None


def slate_tip(tip, day):
    return tip is not None and tip.astimezone(ET).date() == day


def schedules(rows, day):
    """Use only observed pre-tip execution rows; disagreeing tips are ambiguous."""
    tips = defaultdict(set)
    for r in rows:
        g, t = pair(r.get("game")), stamp(r.get("commence_time"))
        observed = stamp(r.get("execution_generated_at_utc"))
        if (r.get("date") == str(day) and g and slate_tip(t, day)
                and observed and observed < t and r.get("capture_class") == "PRETIP_EXECUTION"):
            tips[g].add(t)
    return {g: next(iter(v)) for g, v in tips.items() if len(v) == 1}, sum(len(v) != 1 for v in tips.values())


def snapshots(root, day):
    """Conservative archive write bound (+1s); every row must predate it."""
    base = root / "data/raw"
    valid, rejected = [], 0
    paths = sorted((base / "injury_snapshots" / str(day)).glob("injuries_*.csv.gz"))
    paths += [base / f"injuries_{day}.csv"]
    for p in paths:
        if not p.exists():
            continue
        rows = read_csv(p)
        times = {stamp(r.get("scraped_at")) for r in rows}
        if not rows or None in times or any(r.get("game_date") != str(day) for r in rows):
            rejected += 1
            continue
        if p.suffix == ".gz":
            try:
                bound = datetime.strptime(p.name[len("injuries_"):].split(".")[0], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc) + timedelta(seconds=1)
            except ValueError:
                rejected += 1
                continue
        elif len(times) == 1:
            bound = next(iter(times))
        else:
            rejected += 1
            continue
        if any(t > bound for t in times):
            rejected += 1
            continue
        valid.append((bound, p.name, rows))
    return valid, rejected


def select_snapshot(items, cutoff):
    eligible = [s for s in items if s[0] <= cutoff]
    if not eligible:
        return "MISSING", []
    latest_time = max(s[0] for s in eligible)
    if cutoff - latest_time > MAX_AGE:
        return "STALE", []
    latest = [s for s in eligible if s[0] == latest_time]
    if any(s[2] != latest[0][2] for s in latest):
        return "CONFLICT", []
    # The archive can be newer than the underlying scrape.
    if any(cutoff - stamp(r["scraped_at"]) > MAX_AGE for r in latest[0][2]):
        return "STALE", []
    return "FRESH", latest[0][2]


def prior_candidates(logs, day):
    """Latest prior identity from last 30 days; not an authoritative roster."""
    latest = defaultdict(list)
    low = str(day - timedelta(days=30))
    for r in logs:
        d, pid = r.get("game_date", ""), r.get("player_id", "")
        if low <= d < str(day) and pid and pid.isdigit() and team(r.get("team")) and norm(r.get("player")):
            if not latest[pid] or d > latest[pid][0]["game_date"]:
                latest[pid] = [r]
            elif d == latest[pid][0]["game_date"]:
                latest[pid].append(r)
    choices = []
    name_ids = defaultdict(set)
    for pid, rs in latest.items():
        identities = {(team(r["team"]), norm(r["player"])) for r in rs}
        for _, name in identities:
            name_ids[name].add(pid)
        if len(identities) == 1:
            t, name = next(iter(identities))
            choices.append((pid, t, name))
    return [v for v in choices if len(name_ids[v[2]]) == 1]


def report_status(rows, candidate):
    pid, t, key = candidate
    matches = [r for r in rows if norm(r.get("player")) == key or r.get("player_id") == pid]
    if not matches:
        return "UNLISTED_UNVERIFIED", "NONE"
    statuses, scopes = set(), set()
    for r in matches:
        raw_team = str(r.get("team") or "").strip()
        raw_id = str(r.get("player_id") or "").strip()
        status = str(r.get("severity") or "").upper()
        if (norm(r.get("player")) != key or (raw_team and team(raw_team, codes=True) != t)
                or (raw_id and raw_id != pid) or status not in STATUS):
            return "CONFLICT", "NONE"
        statuses.add(status)
        scopes.add("TEAM_SCOPED" if raw_team else "NAME_ONLY_ADVISORY")
    if len(statuses) != 1:
        return "CONFLICT", "NONE"
    # No verified coverage inferred from either positive row or omission.
    return next(iter(statuses)), "TEAM_SCOPED" if scopes == {"TEAM_SCOPED"} else "NAME_ONLY_ADVISORY"


def box_games(rows, day):
    by_id = defaultdict(list)
    for r in rows:
        if r.get("game_date") == str(day) and r.get("game_id"):
            by_id[r["game_id"]].append(r)
    result = defaultdict(list)
    for event, rs in by_id.items():
        sides = defaultdict(set)
        for r in rs:
            t = team(f'{r.get("team_location", "")} {r.get("team_name", "")}')
            sides[r.get("home_away")].add(t)
        if set(sides) != {"home", "away"} or any(len(v) != 1 or None in v for v in sides.values()):
            continue
        g = (next(iter(sides["away"])), next(iter(sides["home"])))
        result[g].append((event, rs))
    return {g: v[0] for g, v in result.items() if len(v) == 1}


def grade(rows):
    if len(rows) != 1:
        return "UNKNOWN"
    r = rows[0]
    minutes = number(r.get("minutes"))
    dnp = str(r.get("did_not_play", "")).lower()
    if dnp == "true" and (minutes is None or minutes == 0):
        return "DNP_EXPLICIT"
    if dnp == "false" and minutes is not None and minutes > 0:
        return "PLAYED"
    return "UNKNOWN"


def box_team(r):
    return team(f'{r.get("team_location", "")} {r.get("team_name", "")}')


def outcome_for(box, candidate):
    pid, t, name = candidate
    # A historical ID is only matched in the same game and same team, with exact name.
    matches = [r for r in box if box_team(r) == t and r.get("player_id") == pid]
    if len(matches) != 1 or norm(matches[0].get("player_name")) != name:
        return "UNKNOWN"
    return grade(matches)


def final_captures(root, day):
    """Latest eligible raw final capture per unique game; don't infer missing captures."""
    groups = defaultdict(list)
    for p in sorted((root / "data/tracking/final_availability" / str(day)).glob("*.json")):
        j = read_json(p)
        if j.get("date") != str(day):
            continue
        when = stamp(j.get("checked_at_utc"))
        for g in j.get("games", []):
            t = stamp(g.get("tip"))
            teams = g.get("teams", {})
            a, b = (team(teams.get(s, {}).get("name")) for s in ("away", "home"))
            if (a and b and a != b and g.get("event_id") and slate_tip(t, day) and when
                    and stamp(g.get("checked_at_utc")) == when
                    and 5 <= (t - when).total_seconds()/60 <= 20):
                groups[(a, b)].append((when, t, g))
    out = {}
    for g, vals in groups.items():
        if len({(t, r["event_id"]) for _, t, r in vals}) != 1:
            continue
        last = max(v[0] for v in vals)
        ties = [v for v in vals if v[0] == last]
        if all(v[2] == ties[0][2] for v in ties):
            out[g] = ties[0]
    return out


def summarize(counter):
    played, dnp, unknown = [counter.get(v, 0) for v in ("PLAYED", "DNP_EXPLICIT", "UNKNOWN")]
    n = played + dnp + unknown
    return {"n": n, "played": played, "explicit_dnp": dnp, "unknown": unknown,
            "played_rate_known": round(played/(played+dnp), 4) if played+dnp else None,
            "played_rate_bounds": [round(played/n, 4), round((played+unknown)/n, 4)] if n else None}


def run(root, start, end):
    if start > end:
        raise ValueError("start must not exceed end")
    logs = [r for r in read_csv(root / "data/processed/player_logs.csv")
            if str(start - timedelta(days=30)) <= r.get("game_date", "") < str(end)]
    results = defaultdict(Counter)
    coverage, final, transitions, per_day = Counter(), Counter(), Counter(), {}
    starter_exceptions = []
    dates = (start + timedelta(days=i) for i in range((end-start).days+1))
    for day in dates:
        local = Counter()
        scheduled, conflict = schedules(read_json(root / f"data/tracking/execution_daily/{day}.json").get("rows", []), day)
        caps = final_captures(root, day)
        boxes = box_games(read_csv(root / f"data/raw/result_player_box_{day}.csv"), day)
        items, rejected = snapshots(root, day)
        local["schedule_tip_conflicts"] = conflict
        local["rejected_snapshots"] = rejected
        local["execution_games"] = len(scheduled)
        local["box_games"] = len(boxes)
        local["eligible_final_games"] = len(caps)
        candidates = prior_candidates(logs, day)
        for g, tip in scheduled.items():
            if g in caps and caps[g][1] != tip:
                local["execution_final_tip_disagreement_skipped"] += 1
                continue
            local["audited_games"] += 1
            _, box = boxes.get(g, (None, []))
            curr = {c: {} for c in candidates if c[1] in g}
            for horizon in WINDOWS:
                quality, rows = select_snapshot(items, tip - timedelta(minutes=horizon))
                local[f"T{horizon}_{quality}_games"] += 1
                for c in curr:
                    status, scope = report_status(rows, c) if quality == "FRESH" else ("NO_FRESH_REPORT", "NONE")
                    curr[c][horizon] = status, scope
                    label = outcome_for(box, c)
                    results[(str(horizon), status, scope)][label] += 1
            for c, states in curr.items():
                a, b = states[45], states[15]
                if (a[0] in STATUS or b[0] in STATUS) and all(x[0] != "NO_FRESH_REPORT" for x in (a, b)):
                    transitions[f"{a[0]} -> {b[0]}"] += 1
        # Independent lineup cohort: raw capture must match the exact ESPN event AND pair.
        for g, (when, tip, rec) in caps.items():
            event, box = boxes.get(g, (None, []))
            if str(event) != str(rec["event_id"]):
                box = []
            for side, t in zip(("away", "home"), g):
                tr = rec["teams"][side]
                final["team_captures"] += 1
                final["reported_team" if tr.get("injury_status") == "REPORTED" else "unverified_team"] += 1
                if 10 <= (tip-when).total_seconds()/60 <= 15:
                    final["target_window_teams"] += 1
                lineup = tr.get("lineup", {})
                ps = lineup.get("players", [])
                names = [norm(p.get("name")) for p in ps]
                ids = [str(p.get("player_id") or "") for p in ps]
                if (lineup.get("status") != "CONFIRMED" or len(ps) != 5 or not all(names)
                        or len(set(names)) != 5 or not all(ids) or len(set(ids)) != 5
                        or any(p.get("status") != "CONFIRMED" for p in ps)):
                    final["not_confirmed_five"] += 1
                    continue
                final["confirmed_five"] += 1
                # NBA and ESPN ids are separate namespaces; use unique exact name + event + team.
                for p, name in zip(ps, names):
                    matches = [r for r in box if box_team(r) == t and norm(r.get("player_name")) == name]
                    label = grade(matches)
                    final[f"starter_{label}"] += 1
                    if label == "PLAYED":
                        final["starter_box_confirmed_start"] += int(str(matches[0].get("starter")).lower() == "true")
                    else:
                        starter_exceptions.append({"date": str(day), "event_id": str(rec["event_id"]),
                            "team": t, "player": p["name"], "outcome": label,
                            "checked_at_utc": when.isoformat(), "tip": tip.isoformat()})
        per_day[str(day)] = dict(local)
        coverage.update(local)
    return {"start": str(start), "end": str(end), "research_only": True,
            "coverage": dict(coverage), "per_day": per_day,
            "status_outcomes": [{"horizon_minutes": int(h), "status": s, "scope": scope, **summarize(c)}
                                for (h,s,scope),c in sorted(results.items())],
            "report_transitions_involving_explicit_status": dict(transitions), "final_lineup": dict(final),
            "confirmed_starter_exceptions": starter_exceptions}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", type=date.fromisoformat, required=True)
    p.add_argument("--end", type=date.fromisoformat, required=True)
    p.add_argument("--root", type=Path, default=Path("."))
    a = p.parse_args()
    print(json.dumps(run(a.root, a.start, a.end), indent=2))


if __name__ == "__main__":
    main()
