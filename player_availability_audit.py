"""Read-only audit of listed-player injury availability; no model fitting.

Prints JSON to stdout. Writes nothing unless --rows-out names a CSV file for per-record output.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from teams import TEAM_ALIASES

HORIZONS = (60, 15)
MAX_AGE = timedelta(hours=24)
PRIOR_DAYS = 30


def stamp(value):
    try:
        x = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return x.astimezone(timezone.utc) if x.tzinfo else None
    except (ValueError, TypeError):
        return None


def norm(value):
    return "".join(c for c in unicodedata.normalize("NFKD", str(value or "")).casefold()
                   if c.isalnum())


def team(value):
    return TEAM_ALIASES.get(str(value or "").strip(), "")


def pid(value):
    s = str(value or "").strip()
    return s[:-2] if s.endswith(".0") else s


def number(value):
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None


def truth(value):
    return str(value or "").lower() in {"true", "1", "yes"}


def rows(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def status(row):
    raw = re.sub(r"[^A-Z]+", "_", str(row.get("status") or "").upper()).strip("_")
    return raw or "UNKNOWN"


def return_timing(row, day):
    """ESPN's estimated return date relative to the game date, kept separate from status.

    A row listed Out with a return date on the game date is effectively "expected back";
    a return date before the game date is a stale estimate.
    """
    raw = str(row.get("return_date") or "").strip()
    if not raw:
        return "NO_RETURN_DATE"
    try:
        back = date.fromisoformat(raw[:10])
    except ValueError:
        return "INVALID_RETURN_DATE"
    if back < day:
        return "RETURN_BEFORE_GAME_DATE"
    return "RETURN_ON_GAME_DATE" if back == day else "RETURN_AFTER_GAME_DATE"


def prior_index(logs, day):
    """Latest prior appearance, never the target game's roster or outcomes."""
    latest = {}
    names = defaultdict(set)
    for r in logs:
        d = str(r.get("game_date") or "")[:10]
        p, n, t = pid(r.get("player_id")), norm(r.get("player")), team(r.get("team"))
        m = number(r.get("actual_minutes"))
        if not (d and d < day.isoformat() and p and n and t and m is not None and m > 0
                and not truth(r.get("did_not_play"))):
            continue
        names[n].add(p)
        if p not in latest or d > latest[p][0]:
            latest[p] = (d, {t})
        elif d == latest[p][0]:
            latest[p][1].add(t)
    return latest, names


def resolve(row, index, day):
    latest, names = index
    p, n = pid(row.get("player_id")), norm(row.get("player"))
    matches = names.get(n, set())
    if p:
        if matches and p not in matches:
            return None, "ID_NAME_CONFLICT"
        method = "SOURCE_ID"
    elif len(matches) == 1:
        p = next(iter(matches))
        method = "PRIOR_UNIQUE_NAME"
    else:
        return None, "AMBIGUOUS_NAME" if matches else "NO_PRIOR_ID"
    if p not in latest:
        return None, "NO_PRIOR_TEAM"
    d, teams = latest[p]
    if len(teams) != 1:
        return None, "AMBIGUOUS_PRIOR_TEAM"
    if (day - date.fromisoformat(d)).days > PRIOR_DAYS:
        return None, "STALE_PRIOR_TEAM"
    t = next(iter(teams))
    if str(row.get("team") or "").strip():
        if not team(row["team"]):
            return None, "UNKNOWN_SOURCE_TEAM"
        if team(row["team"]) != t:
            return None, "TEAM_CONFLICT"
    return (p, t), method


def schedule(execution, day):
    """Only games with pre-tip execution evidence; not a full schedule census."""
    tips = defaultdict(set)
    for r in execution:
        if r.get("date") != day.isoformat():
            continue
        parts = str(r.get("game") or "").split(" @ ")
        pair = tuple(team(x) for x in parts)
        tip = stamp(r.get("commence_time"))
        generated = stamp(r.get("execution_generated_at_utc") or
                          r.get("prediction_generated_at_utc"))
        if len(pair) == 2 and all(pair) and tip and generated and generated < tip:
            tips[pair].add(tip)
    unique = {pair: next(iter(ts)) for pair, ts in tips.items() if len(ts) == 1}
    counts = Counter(t for pair in unique for t in pair)
    return {pair: tip for pair, tip in unique.items() if all(counts[t] == 1 for t in pair)}


def snapshot(path, day):
    data = rows(path)
    times = [stamp(r.get("scraped_at")) for r in data]
    file_time = None
    if path.suffix == ".gz":
        match = re.fullmatch(r"injuries_(\d{8}T\d{6}Z)(?:_\d+)?\.csv\.gz", path.name)
        if not match:
            raise ValueError("unrecognized archive name")
        file_time = datetime.strptime(match[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    if any(t is None for t in times) or any(
            r.get("game_date") != day.isoformat() for r in data):
        raise ValueError("missing timestamp or wrong slate date")
    candidates = times + ([file_time] if file_time else [])
    if not candidates:
        raise ValueError("empty daily file without timestamp")
    return max(candidates), data


def choose(snapshots, cutoff):
    valid = [(t, data) for t, data in snapshots if timedelta(0) <= cutoff - t <= MAX_AGE]
    if not valid:
        return None, "NO_TIMELY_SNAPSHOT"
    newest = max(t for t, _ in valid)
    tied = [data for t, data in valid if t == newest]
    if any(data != tied[0] for data in tied[1:]):
        return None, "CONFLICTING_SNAPSHOTS"
    return (newest, tied[0]), "TIMELY_SNAPSHOT" if tied[0] else "EMPTY_SNAPSHOT"


def box_index(box):
    index = defaultdict(list)
    for r in box:
        t = team(r.get("team_abbr")) or team(
            str(r.get("team_location", "")) + " " + str(r.get("team_name", "")))
        p = pid(r.get("player_id"))
        if t and p:
            index[p, t].append(r)
    return index


def box_minutes(matches):
    return number(matches[0].get("minutes")) if len(matches) == 1 else None


def outcome(matches):
    if len(matches) != 1:
        return "UNKNOWN_BOX_MATCH"
    r = matches[0]
    m = number(r.get("minutes"))
    dnp = truth(r.get("did_not_play"))
    if dnp and (m is None or m == 0):
        return "DNP"
    if m is not None and m > 0 and not dnp:
        return "PLAYED"
    return "UNKNOWN_BOX_STATUS"


def audit_day(root, day, logs):
    raw = root / "data/raw"
    d = day.isoformat()
    execution = root / "data/tracking/execution_daily" / (d + ".json")
    box_path = raw / ("result_player_box_" + d + ".csv")
    paths = sorted((raw / "injury_snapshots" / d).glob("injuries_*.csv.gz"))
    daily = raw / ("injuries_" + d + ".csv")
    if daily.exists():
        paths.append(daily)
    snapshots, invalid, quality = [], [], []
    for path in paths:
        try:
            taken, data = snapshot(path, day)
        except (ValueError, OSError, csv.Error) as exc:
            invalid.append({"file": str(path.relative_to(root)), "reason": str(exc)})
            continue
        snapshots.append((taken, data))
        quality.append({"file": str(path.relative_to(root)), "taken": taken.isoformat(),
                        "rows": len(data), "missing_id": sum(not pid(r.get("player_id")) for r in data),
                        "missing_team": sum(not team(r.get("team")) for r in data),
                        "raw_status": dict(Counter(status(r) for r in data))})
    result = {"date": d, "snapshot_quality": quality, "invalid_snapshots": invalid,
              "missing_execution": not execution.exists(), "missing_box": not box_path.exists(),
              "games": [], "identity_exclusions": {}, "identity_resolved": {}, "records": []}
    if not execution.exists():
        return result
    games = schedule(json.loads(execution.read_text(encoding="utf-8")).get("rows", []), day)
    prior = prior_index(logs, day)
    box = box_index(rows(box_path)) if box_path.exists() else {}
    # Identity resolution is counted once per chosen snapshot over all of its rows, league-wide
    # (an unresolved row has no team, so it cannot be attributed to a game). Resolved and
    # excluded counts share that basis; outcome counts cover only the slate games' teams.
    seen_snapshots = set()
    exclusions, resolved = Counter(), Counter()
    for pair, tip in sorted(games.items()):
        for horizon in HORIZONS:
            chosen, coverage = choose(snapshots, tip - timedelta(minutes=horizon))
            item = {"game": " @ ".join(pair), "tip": tip.isoformat(), "horizon": horizon,
                    "coverage": coverage, "counts": []}
            result["games"].append(item)
            if not chosen or not chosen[1]:
                continue
            taken, data = chosen
            item["snapshot"] = taken.isoformat()
            first_use = taken not in seen_snapshots
            seen_snapshots.add(taken)
            candidates, names = defaultdict(list), {}
            for r in data:
                key, reason = resolve(r, prior, day)
                if first_use:
                    (exclusions if not key else resolved)[reason] += 1
                if key and key[1] in pair:
                    candidates[key].append((status(r), return_timing(r, day),
                                            str(r.get("source") or "UNKNOWN"), reason))
                    names[key] = (str(r.get("player") or ""), str(r.get("return_date") or ""))
            counts = Counter()
            for key, labels in candidates.items():
                if len(set(labels)) != 1:
                    label = ("UNKNOWN", "UNKNOWN", "UNKNOWN", "CONFLICTING_RECORDS")
                    result_ = "UNRESOLVED"
                else:
                    label, result_ = labels[0], outcome(box.get(key, []))
                counts[(*label, result_)] += 1
                result["records"].append({
                    "date": d, "game": item["game"], "tip": item["tip"], "horizon": horizon,
                    "snapshot": item["snapshot"], "player": names[key][0], "player_id": key[0],
                    "team": key[1], "status": label[0], "return_date": names[key][1],
                    "return_timing": label[1], "source": label[2], "identity": label[3],
                    "outcome": result_, "box_minutes": box_minutes(box.get(key, []))})
            item["counts"] = [
                {"status": s, "return_timing": rt, "source": src, "identity": method, "outcome": o, "n": n}
                for (s, rt, src, method, o), n in sorted(counts.items())]
    result["identity_exclusions"] = dict(exclusions)
    result["identity_resolved"] = dict(resolved)
    return result


def outcome_coverage(counts):
    """Per horizon and raw status: how many listed records have an explicit box outcome."""
    table = defaultdict(Counter)
    for r in counts:
        table[r["horizon"], r["status"]][r["outcome"]] += r["n"]
    out = []
    for (h, s), c in sorted(table.items()):
        total = sum(c.values())
        labelled = c["PLAYED"] + c["DNP"]
        out.append({"horizon": h, "status": s, "records": total, "played": c["PLAYED"], "dnp": c["DNP"],
                    "unknown": total - labelled, "labelled_share": labelled / total if total else None})
    return out


def run(start, end, root=Path(".")):
    if end < start or (end - start).days > 119:
        raise ValueError("require an ordered range of at most 120 days")
    logs = rows(root / "data/processed/player_logs.csv")
    dates = [audit_day(root, start + timedelta(days=i), logs)
             for i in range((end - start).days + 1)]
    summary, coverage, excluded, resolved = Counter(), Counter(), Counter(), Counter()
    shared = 0
    for day in dates:
        excluded.update(day["identity_exclusions"])
        resolved.update(day["identity_resolved"])
        used = defaultdict(dict)
        for game in day["games"]:
            h = game["horizon"]
            coverage[h, game["coverage"]] += 1
            if "snapshot" in game:
                used[game["game"]][h] = game["snapshot"]
            for r in game["counts"]:
                summary[h, r["status"], r["return_timing"], r["source"], r["identity"], r["outcome"]] += r["n"]
        shared += sum(len(v) == len(HORIZONS) and len(set(v.values())) == 1 for v in used.values())
    counts = [{"horizon": h, "status": s, "return_timing": rt, "source": src, "identity": method,
               "outcome": o, "n": n} for (h, s, rt, src, method, o), n in sorted(summary.items())]
    return {"policy": "READ_ONLY_DATA_QUALITY_NO_MODEL_FIT", "start": start.isoformat(),
            "end": end.isoformat(), "days": dates,
            "coverage": [{"horizon": h, "status": s, "games": n} for (h, s), n in sorted(coverage.items())],
            "games_with_same_snapshot_at_both_horizons": shared,
            "identity_resolution_per_chosen_snapshot": {"resolved": dict(resolved), "excluded": dict(excluded)},
            "counts": counts,
            "outcome_coverage": outcome_coverage(counts),
            "limitations": ["Listed players only; not a roster census.",
                            "Latest prior team is inferred, not confirmed current roster membership.",
                            "Missing box rows are unknown, never DNP.",
                            "Identity counts are league-wide per chosen snapshot; outcome counts cover slate teams only.",
                            "Both horizons may use the same snapshot; they are not independent observations.",
                            "Explicit box matches are selected; do not estimate population play probabilities.",
                            "Snapshot timestamp is collection time, not official status publication time.",
                            "Coverage counts archived execution games, not the complete NBA schedule."]}


RECORD_FIELDS = ["date", "game", "tip", "horizon", "snapshot", "player", "player_id", "team", "status",
                 "return_date", "return_timing", "source", "identity", "outcome", "box_minutes"]


def write_records(report, path):
    """Per-record rows for tracing anomalies; written only when explicitly requested."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=RECORD_FIELDS)
        w.writeheader()
        for day in report["days"]:
            w.writerows(day["records"])


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", required=True, type=date.fromisoformat)
    p.add_argument("--end", required=True, type=date.fromisoformat)
    p.add_argument("--root", type=Path, default=Path("."))
    p.add_argument("--rows-out", type=Path, help="optional CSV of per-record rows (the only write)")
    p.add_argument("--include-records", action="store_true",
                   help="also keep per-record rows in the JSON (omitted by default)")
    a = p.parse_args(argv)
    report = run(a.start, a.end, a.root)
    if a.rows_out:
        write_records(report, a.rows_out)
    if not a.include_records:
        for day in report["days"]:
            day.pop("records", None)
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
