"""Read-only audit of listed-player injury availability; no model fitting or writes."""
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
    if len(teams) != 1 or (day - date.fromisoformat(d)).days > PRIOR_DAYS:
        return None, "STALE_OR_AMBIGUOUS_TEAM"
    t = next(iter(teams))
    if row.get("team") and team(row["team"]) != t:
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
              "games": [], "identity_exclusions": {}}
    if not execution.exists():
        return result
    games = schedule(json.loads(execution.read_text(encoding="utf-8")).get("rows", []), day)
    prior = prior_index(logs, day)
    box = box_index(rows(box_path)) if box_path.exists() else {}
    # Count identity failures once per chosen snapshot, rather than once per game.
    seen_snapshots = set()
    exclusions = Counter()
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
            candidates = defaultdict(list)
            for r in data:
                key, reason = resolve(r, prior, day)
                if not key:
                    if taken not in seen_snapshots:
                        exclusions[reason] += 1
                elif key[1] in pair:
                    candidates[key].append((status(r), str(r.get("source") or "UNKNOWN"), reason))
            seen_snapshots.add(taken)
            counts = Counter()
            for key, labels in candidates.items():
                if len(set(labels)) != 1:
                    counts["UNKNOWN", "UNKNOWN", "CONFLICTING_RECORDS", "UNRESOLVED"] += 1
                    continue
                label, source, method = labels[0]
                counts[label, source, method, outcome(box.get(key, []))] += 1
            item["counts"] = [
                {"status": s, "source": src, "identity": method, "outcome": o, "n": n}
                for (s, src, method, o), n in sorted(counts.items())]
    result["identity_exclusions"] = dict(exclusions)
    return result


def run(start, end, root=Path(".")):
    if end < start or (end - start).days > 119:
        raise ValueError("require an ordered range of at most 120 days")
    logs = rows(root / "data/processed/player_logs.csv")
    dates = [audit_day(root, start + timedelta(days=i), logs)
             for i in range((end - start).days + 1)]
    summary = Counter()
    coverage = Counter()
    for day in dates:
        for game in day["games"]:
            h = game["horizon"]
            coverage[h, game["coverage"]] += 1
            for r in game["counts"]:
                summary[h, r["status"], r["source"], r["identity"], r["outcome"]] += r["n"]
    return {"policy": "READ_ONLY_DATA_QUALITY_NO_MODEL_FIT", "start": start.isoformat(),
            "end": end.isoformat(), "days": dates,
            "coverage": [{"horizon": h, "status": s, "games": n} for (h, s), n in sorted(coverage.items())],
            "counts": [{"horizon": h, "status": s, "source": src, "identity": method,
                        "outcome": o, "n": n} for (h, s, src, method, o), n in sorted(summary.items())],
            "limitations": ["Listed players only; not a roster census.",
                            "Latest prior team is inferred, not confirmed current roster membership.",
                            "Missing box rows are unknown, never DNP.",
                            "Explicit box matches are selected; do not estimate population play probabilities.",
                            "Snapshot timestamp is collection time, not official status publication time.",
                            "Coverage counts archived execution games, not the complete NBA schedule."]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", required=True, type=date.fromisoformat)
    p.add_argument("--end", required=True, type=date.fromisoformat)
    p.add_argument("--root", type=Path, default=Path("."))
    a = p.parse_args()
    print(json.dumps(run(a.start, a.end, a.root), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
