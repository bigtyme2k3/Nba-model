"""One-slate, local registry/roster quality and injury tracking shadow refresh.

No collectors, model calls, schedules, or production writes. A source listing
is evidence, not authenticated roster membership or game availability.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from player_registry import (
    CURRENT, ET, EVIDENCE, HOOPR, ID_NAMESPACE, INJURY, ROSTER_MAX_AGE,
    IdentitySeed, RegistryError, athlete_id, audit, day, load_csv, name_key,
    roster_payload_rows, stamp, team, v,
)
from teams import TEAM_ESPN_ID

SEED_FIELDS = {"season", "team_id", "athlete_id", "display_name", "full_name"}
LEAGUE = set(TEAM_ESPN_ID)
SEASON_IDS = {str(tid): t for t, tid in TEAM_ESPN_ID.items()}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def csv_bytes(raw, fields):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8")))
    if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)) or not fields <= set(reader.fieldnames):
        raise RegistryError("Unexpected or duplicate CSV columns")
    return list(reader)


def seed_from_release(raw, meta, slate, as_of):
    """SportsDataverse roster-release schema. ALWAYS identity only.

    A file's publication/download time is not the roster observation time.
    Keep it out of team assertions even if the asset was recently downloaded.
    """
    if not isinstance(meta, dict) or not {"sha256", "retrieved_at", "source_url"} <= meta.keys():
        raise RegistryError("Roster seed requires SHA-256, retrieval instant and source URL")
    if meta["sha256"] != digest(raw):
        raise RegistryError("Roster seed SHA-256 mismatch")
    retrieved = stamp(meta["retrieved_at"])
    if retrieved > as_of:
        raise RegistryError("Roster seed retrieved after audit")
    source = meta["source_url"]
    if not isinstance(source, str) or not source.startswith(
            "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_nba_rosters/"):
        raise RegistryError("Unsupported roster seed provenance")
    expected = str(slate.year + (slate.month >= 7))
    if source.rsplit("/", 1)[-1] != f"rosters_{expected}.csv":
        raise RegistryError("Roster seed source season mismatch")
    seeds = set()
    rows = csv_bytes(raw, SEED_FIELDS)
    if not rows:
        raise RegistryError("Empty roster seed")
    for row in rows:
        if v(row, "season") != expected or v(row, "team_id") not in SEASON_IDS:
            raise RegistryError("Unexpected roster seed season or franchise ID")
        name = v(row, "display_name") or v(row, "full_name")
        if not name_key(name):
            raise RegistryError("Missing roster seed name")
        seeds.add(IdentitySeed(name, athlete_id(v(row, "athlete_id")), source))
    return sorted(seeds, key=lambda r: (r.name, r.player_id)), {
        "role": "IDENTITY_ONLY", "rows": len(rows), "unique_name_id_pairs": len(seeds),
        "source": source, "retrieved_at": retrieved.isoformat(),
        "membership_verified": False, "capture_time_verified": False,
        "sha256": digest(raw),
    }


def inspect_bundle(bundle, slate, as_of):
    """Validate current-snapshot structure and declared freshness team by team.

    source_as_of is an operator-supplied roster observation timestamp, not
    download time. Missing/stale/future timestamps cannot authorize team evidence.
    Duplicate current cross-team identities are blocked, even if captures differ
    by a few seconds. Structurally complete is not source authentication.
    """
    if bundle is None:
        bundle = {"captures": []}
    if not isinstance(bundle, dict) or not isinstance(bundle.get("captures"), list):
        raise RegistryError("Expected captures array")
    expected = slate.year + (slate.month >= 7)
    by_team = defaultdict(list)
    for cap in bundle["captures"]:
        if not isinstance(cap, dict) or not {"team_id", "observed_at", "source", "payload"} <= cap.keys():
            raise RegistryError("Invalid roster capture metadata")
        t = SEASON_IDS.get(str(cap["team_id"]))
        if not t:
            raise RegistryError("Unrecognized ESPN roster team ID")
        by_team[t].append(cap)
    states, fresh, seeds = {}, [], set()
    for t in sorted(LEAGUE):
        caps = by_team[t]
        if not caps:
            states[t] = {"status": "MISSING", "rows": 0}
            continue
        if len(caps) != 1:
            # Ambiguous snapshots: none contributes current membership or IDs.
            states[t] = {"status": "DUPLICATE_CAPTURE", "rows": 0}
            continue
        cap = caps[0]
        try:
            observed = stamp(cap["observed_at"])
            rows = roster_payload_rows(cap["payload"], team_id=cap["team_id"],
                                       observed_at=cap["observed_at"], source=cap["source"],
                                       expected_season=expected)
            declared = stamp(cap["source_as_of"]) if cap.get("source_as_of") else None
        except (RegistryError, TypeError):
            states[t] = {"status": "INVALID", "rows": 0}
            continue
        if observed > as_of or (declared and declared > observed):
            states[t] = {"status": "FUTURE_OR_INCONSISTENT_TIME", "rows": 0}
            continue
        seeds.update(IdentitySeed(r["player"], r["player_id"], r["source"]) for r in rows)
        fresh_enough = declared is not None and as_of - declared <= ROSTER_MAX_AGE
        if not fresh_enough:
            status = "STALE_SOURCE" if declared else "SOURCE_TIME_UNKNOWN"
        elif as_of - observed > ROSTER_MAX_AGE:
            status = "STALE_CAPTURE"
        else:
            status = "FRESH_DECLARED"
            # Use the declared source observation time for ordering, keeping the
            # actual acquisition time separate. Never backdate acquisition.
            for row in rows:
                # Separate source observation and capture knowledge time.
                row["kind"] = "ROSTER_SNAPSHOT"
                row["effective_at"] = declared.isoformat()
                fresh.append(row)
        states[t] = {"status": status, "rows": len(rows),
                     "observed_at": observed.isoformat(),
                     "source_as_of": declared.isoformat() if declared else None,
                     "source": cap["source"]}

    # Cross-team collisions are not resolved by arbitrary capture order.
    ids, names = defaultdict(set), defaultdict(set)
    for r in fresh:
        ids[r["player_id"]].add((r["team"], name_key(r["player"])))
        names[name_key(r["player"])].add((r["team"], r["player_id"]))
    bad_ids = {i for i, keys in ids.items() if len(keys) > 1}
    bad_names = {n for n, keys in names.items() if len(keys) > 1}
    while True:
        before = (len(bad_ids), len(bad_names))
        for r in fresh:
            if r["player_id"] in bad_ids:
                bad_names.add(name_key(r["player"]))
            if name_key(r["player"]) in bad_names:
                bad_ids.add(r["player_id"])
        if before == (len(bad_ids), len(bad_names)):
            break
    usable = []
    for r in fresh:
        if r["player_id"] in bad_ids or name_key(r["player"]) in bad_names:
            states[r["team"]]["status"] = "IDENTITY_CONFLICT"
        else:
            usable.append(r)
    # If the capture itself is inconsistent, suppress all team assertions from it.
    usable = [r for r in usable if states[r["team"]]["status"] == "FRESH_DECLARED"]
    fresh_teams = {t for t, s in states.items() if s["status"] == "FRESH_DECLARED"}
    return usable, seeds, bad_names, bad_ids, {
        "teams_expected": len(LEAGUE), "teams_fresh_declared": len(fresh_teams),
        "team_states": states, "team_state_counts": dict(Counter(s["status"] for s in states.values())),
        "structurally_complete": fresh_teams == LEAGUE,
        "cross_team_conflicting_ids": len(bad_ids), "cross_team_conflicting_names": len(bad_names),
        "source_authentication": "NOT_PERFORMED", "membership_verified": False,
    }


def load_injuries(path, as_of):
    raw = path.read_bytes()
    payload = gzip.decompress(raw) if path.suffix == ".gz" else raw
    rows = csv_bytes(payload, INJURY)
    capture = None
    if path.suffix == ".gz":
        m = re.fullmatch(r"injuries_(\d{8}T\d{6}Z)(?:_\d+)?\.csv\.gz", path.name)
        if not m:
            raise RegistryError("Unrecognized immutable snapshot filename")
        capture = datetime.strptime(m.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc) + timedelta(seconds=1)
        if capture > as_of or any(stamp(v(r, "scraped_at")) > capture for r in rows):
            raise RegistryError("Injury archive timing inconsistent with cutoff")
    return rows, {"sha256": digest(raw), "filename": path.name,
                  "archive_capture_upper_bound": capture.isoformat() if capture else None,
                  "capture_kind": "IMMUTABLE_FILENAME_BOUND" if capture else "DATED_CSV_ONLY"}


def slate_teams(payload, slate, as_of):
    if not isinstance(payload, dict) or payload.get("date") != slate.isoformat() or not isinstance(payload.get("games"), list):
        raise RegistryError("Invalid dated slate prediction payload")
    if stamp(payload.get("generated")) > as_of:
        raise RegistryError("Slate forecast generated after audit cutoff")
    seen = set()
    for g in payload["games"]:
        try:
            a, h = team(g["away"]["name"]), team(g["home"]["name"])
        except (KeyError, TypeError):
            raise RegistryError("Invalid slate game labels")
        if a == h or a in seen or h in seen:
            raise RegistryError("Duplicate/self team in slate")
        seen.update((a, h))
    return seen


def valid_id(value):
    try:
        athlete_id(value)
        return True
    except RegistryError:
        return False


def run_daily(current, hoopr, evidence, injuries, slate, as_of, expected_teams,
              *, bundle=None, release_seeds=()):
    if not set(expected_teams) <= LEAGUE:
        raise RegistryError("Unknown slate team")
    snapshot, seeds, bad_names, bad_ids, coverage = inspect_bundle(bundle, slate, as_of)
    result = audit(current, hoopr, list(evidence) + snapshot, injuries, slate, as_of,
                   set(release_seeds) | seeds)
    fresh_pairs = {(name_key(r["player"]), r["team"], r["player_id"]) for r in snapshot}
    team_rows = {t: {"candidate_injury_rows": 0, "fresh_roster_listing_matches": 0,
                    "injury_submission_verified": False} for t in sorted(expected_teams)}
    counts = Counter()
    per_name = Counter(name_key(v(r, "player")) for r in injuries)
    for x in result["enriched_injury_rows"]:
        original, identity = x["original"], x["identity"]
        key = name_key(v(original, "player"))
        raw_team = v(original, "team")
        try:
            team(raw_team)
        except RegistryError:
            counts["raw_team_missing_or_invalid"] += 1
        if not valid_id(v(original, "player_id")):
            counts["raw_id_missing_or_invalid"] += 1
        if per_name[key] > 1:
            counts["raw_duplicate_name_rows"] += 1
        if key in bad_names or identity["player_id"] in bad_ids:
            identity.update(team_candidate=None, player_id=None, resolution="ROSTER_SNAPSHOT_IDENTITY_CONFLICT")
        candidate = identity["team_candidate"]
        pid = identity["player_id"]
        if candidate:
            counts["candidate_team_rows"] += 1
        if pid:
            counts["candidate_id_rows"] += 1
        if candidate and pid:
            counts["candidate_both_rows"] += 1
        exact = (key, candidate, pid) in fresh_pairs
        x["fresh_roster_listing_match"] = exact
        x["injury_availability_verified"] = False
        x["model_override"] = False
        if exact:
            counts["fresh_roster_listing_matches"] += 1
        if candidate in team_rows:
            team_rows[candidate]["candidate_injury_rows"] += 1
            if exact:
                team_rows[candidate]["fresh_roster_listing_matches"] += 1
        if candidate is None or pid is None:
            counts["unresolved_identity_rows"] += 1
    for key, identity in result["registry"].items():
        if key in bad_names or identity["player_id"] in bad_ids:
            identity.update(team_candidate=None, player_id=None, resolution="ROSTER_SNAPSHOT_IDENTITY_CONFLICT")
    # Recompute after collision suppression; avoid stale summary percentages.
    result["resolution_counts"] = dict(Counter(x["identity"]["resolution"] for x in result["enriched_injury_rows"]))
    for k in ("candidate_team_rows", "candidate_id_rows", "candidate_both_rows"):
        result[k] = counts[k]
    result["registry_unique_candidate_ids"] = len({r["player_id"] for r in result["registry"].values() if r["player_id"]})
    quality = {k: counts[k] for k in ("raw_team_missing_or_invalid", "raw_id_missing_or_invalid",
                  "raw_duplicate_name_rows", "candidate_team_rows", "candidate_id_rows",
                  "candidate_both_rows", "fresh_roster_listing_matches", "unresolved_identity_rows")}
    quality.update(status="EMPTY_UNKNOWN" if not injuries else "REVIEW_REQUIRED" if (
        counts["raw_team_missing_or_invalid"] or counts["raw_id_missing_or_invalid"] or
        counts["raw_duplicate_name_rows"] or counts["unresolved_identity_rows"] or not coverage["structurally_complete"]
    ) else "FIELDS_COMPLETE_NOT_VERIFIED", injury_submission_verified=False)
    return {"schema": "daily_registry_injury_shadow_v1", "slate_date": slate.isoformat(),
            "as_of": as_of.isoformat(), "mode": "OFFLINE_ADVISORY_ONLY", "model_override": False,
            "roster_snapshot": coverage, "injury_rows": len(injuries),
            "injury_identity_quality": quality, "slate_teams": team_rows,
            "registry_audit": result}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--slate-date", required=True)
    p.add_argument("--as-of", required=True)
    p.add_argument("--current-box", type=Path, required=True)
    p.add_argument("--hoopr-box", type=Path, action="append", default=[])
    p.add_argument("--injury-snapshot", type=Path, required=True)
    p.add_argument("--slate-json", type=Path, required=True)
    p.add_argument("--roster-bundle", type=Path)
    p.add_argument("--roster-seed", type=Path)
    p.add_argument("--seed-metadata", type=Path)
    p.add_argument("--evidence", type=Path)
    args = p.parse_args()
    try:
        slate, as_of = day(args.slate_date), stamp(args.as_of)
        current, ch = load_csv(args.current_box, CURRENT)
        old, oh = [], []
        for path in args.hoopr_box:
            rows, h = load_csv(path, HOOPR)
            old.extend(rows)
            oh.append(h)
        evidence, eh = load_csv(args.evidence, EVIDENCE) if args.evidence else ([], None)
        injuries, snapshot_meta = load_injuries(args.injury_snapshot, as_of)
        sr = args.slate_json.read_bytes()
        expected = slate_teams(json.loads(sr), slate, as_of)
        br = args.roster_bundle.read_bytes() if args.roster_bundle else None
        if bool(args.roster_seed) != bool(args.seed_metadata):
            raise RegistryError("Roster seed requires metadata sidecar")
        seeds, seed_meta = ([], None)
        if args.roster_seed:
            seeds, seed_meta = seed_from_release(args.roster_seed.read_bytes(),
                         json.loads(args.seed_metadata.read_bytes()), slate, as_of)
        result = run_daily(current, old, evidence, injuries, slate, as_of, expected,
                           bundle=json.loads(br) if br else None, release_seeds=seeds)
        result["injury_snapshot"] = snapshot_meta
        result["roster_release_seed"] = seed_meta
        result["input_hashes"] = {"current_box": ch, "hoopr_boxes": oh, "evidence": eh,
                                  "slate_json": digest(sr), "roster_bundle": digest(br) if br else None}
    except (RegistryError, OSError, csv.Error, json.JSONDecodeError, UnicodeError, TypeError, ValueError) as exc:
        p.exit(2, f"Registry shadow refresh rejected: {exc}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
