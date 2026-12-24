"""Prepare an Analytics-only update from committed archives, never collect or publish.

The caller promotes the candidate only after success. Unchanged partitions keep
their original bytes and provenance; no-change runs keep the previous manifest.
"""
from __future__ import annotations

import argparse
import gzip
import json
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from research import advanced_metrics_warehouse as warehouse
from research import export_analytics_dashboard as exporter

SCOPES = ("player", "team", "wowy")
PROVENANCE = ("source_commit", "as_of_exclusive")


def read_json(path):
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            return json.load(stream)
    return json.loads(path.read_text(encoding="utf-8"))


def identity(manifest, part):
    return {key: part.get(key, manifest[key]) for key in PROVENANCE}


def parts(manifest):
    return {(p["season"], p["phase"]): p for p in manifest["partitions"]}


def asset(root, key, scope):
    return root / f"{key[0]}-{key[1]}-{scope}.json.gz"


def payload(root, manifest, part, scope):
    key = (part["season"], part["phase"])
    data = read_json(asset(root, key, scope))
    expected = {"schema": manifest["schema"], **identity(manifest, part),
                "season": key[0], "phase": key[1], "scope": scope}
    if any(data.get(k) != v for k, v in expected.items()):
        raise ValueError(f"Snapshot identity mismatch: {key} {scope}")
    field = "games" if scope == "wowy" else "rows"
    length = part["team_games"] if scope == "wowy" else part["counts"][scope]
    if len(data[field]) != length:
        raise ValueError(f"Snapshot coverage mismatch: {key} {scope}")
    return data[field]


def game_index(games):
    index = {(g[1], g[2]): g for g in games}
    if len(index) != len(games):
        raise ValueError("Duplicate game/team identity")
    return index


def guard_game_coverage(old, new):
    old_index, new_index = game_index(old), game_index(new)
    if not old_index.keys() <= new_index.keys():
        raise ValueError("Previously published team games missing")
    for key, before in old_index.items():
        after = new_index[key]
        if before[0] != after[0]:
            raise ValueError(f"Previously published game date changed: {key}")
        if before[8] == 1 and after[8] != 1:
            raise ValueError(f"Previously complete roster is incomplete: {key}")
        # Injury classifications can be corrected as new box evidence arrives.
        # Do not let a truncated player source silently delete played observations.
        old_played = {p[0] for p in before[9] if p[1] == "P"}
        new_played = {p[0] for p in after[9] if p[1] == "P"}
        if not old_played <= new_played:
            raise ValueError(f"Previously played player missing: {key}")


def reuse_unchanged(previous, candidate):
    old = read_json(previous / "manifest.json")
    new = read_json(candidate / "manifest.json")
    if (old["schema"] != new["schema"] or old["warehouse_version"] != new["warehouse_version"]
            or new["as_of_exclusive"] < old["as_of_exclusive"]):
        raise ValueError("Incompatible or older snapshot")
    if old["catalog"] != new["catalog"]:
        raise ValueError("Metric catalog changed; manual review required")
    old_parts, new_parts = parts(old), parts(new)
    if not old_parts.keys() <= new_parts.keys():
        raise ValueError("Previously published partition missing")
    changed = []
    for key, part in new_parts.items():
        if key not in old_parts:
            changed.append(key)
            continue
        prior = old_parts[key]
        payloads = {scope: (payload(previous, old, prior, scope),
                            payload(candidate, new, part, scope)) for scope in SCOPES}
        guard_game_coverage(*payloads["wowy"])
        if all(a == b for a, b in payloads.values()):
            # Keep all three assets on the same per-partition identity.
            for scope in SCOPES:
                shutil.copyfile(asset(previous, key, scope), asset(candidate, key, scope))
            part.update(identity(old, prior))
        else:
            changed.append(key)
    if changed:
        exporter.write(candidate / "manifest.json", new)
    else:
        shutil.copyfile(previous / "manifest.json", candidate / "manifest.json")
    return changed


def guard_recent_scores(raw, asof, previous_last, candidate):
    """Use the existing dated score files as an independent completeness check.

    Only dates after the old snapshot's last actual game and before the cutoff
    are checked; a missing dated score file is not proof that no game occurred.
    """
    manifest = read_json(candidate / "manifest.json")
    games = {}
    for key, part in parts(manifest).items():
        if part["last_date"] <= previous_last:
            continue
        for g in payload(candidate, manifest, part, "wowy"):
            games.setdefault(g[1], []).append(g)
    for file in sorted(raw.glob("scores_????-??-??.csv")):
        day = file.stem.removeprefix("scores_")
        if not previous_last < day < asof:
            continue
        for row in warehouse.read_rows(file):
            if (row.get("game_date") != day or row.get("status") != "STATUS_FINAL"
                    or warehouse.boolean(row.get("is_final")) is not True):
                continue
            gid = row.get("game_id")
            actual = games.get(gid, [])
            scores = sorted(warehouse.count(row.get(k)) for k in ("home_score", "away_score")
                            if warehouse.count(row.get(k)) is not None)
            if (len(actual) != 2 or any(g[0] != day for g in actual)
                    or scores != sorted(g[4] for g in actual)):
                raise ValueError(f"Final dated score is missing or conflicts with Analytics: {day} {gid}")


def prepare(raw, previous, out, asof, source_commit):
    if out.exists():
        raise FileExistsError("Choose a fresh candidate directory")
    if not warehouse.valid_day(asof):
        raise ValueError("Invalid cutoff")
    prior = read_json(previous / "manifest.json")
    # Archive source mapping is intentionally fixed until the next season is
    # audited. Never quietly publish the previous season as a current refresh.
    if warehouse.season_start(asof) != 2026:
        raise ValueError("Review and update warehouse archive mapping for the new season")
    with tempfile.TemporaryDirectory(prefix="nba-analytics-") as tmp:
        temp = Path(tmp)
        db, candidate = temp / "warehouse.sqlite", temp / "candidate"
        report = warehouse.build(raw, db, asof, source_commit)
        if report["integrity_check"] != "ok":
            raise ValueError("Warehouse integrity check failed")
        current = next(x for x in report["ingests"] if x["source"] == "espn_current_2026")
        if current["accepted_games"] != current["eligible_final_games"]:
            raise ValueError(f"Current season has missing/invalid final team boxes: {current}")
        exporter.export(db, candidate)
        guard_recent_scores(raw, asof, prior["latest_game_date"], candidate)
        changed = reuse_unchanged(previous, candidate)
        shutil.copytree(candidate, out)
        result = read_json(out / "manifest.json")
    return {"changed_partitions": changed, "total_games": result["total_games"],
            "latest_game_date": result["latest_game_date"],
            "as_of_exclusive": result["as_of_exclusive"],
            "current_coverage": current,
            "injury_exclusions": next(x["exclusions"] for x in report["ingests"]
                                      if x["source"] == "injury_reports")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--previous", type=Path, default=Path("docs/analytics-data"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--as-of", default=datetime.now(ZoneInfo("America/New_York")).date().isoformat())
    parser.add_argument("--source-commit", required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.raw,args.previous,args.out,args.as_of,args.source_commit), indent=2))


if __name__ == "__main__":
    main()
