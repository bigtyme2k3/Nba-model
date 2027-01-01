"""Offline, advisory ESPN player identity registry and injury-row enrichment.

Input files are supplied by an operator. This module makes no network calls,
does not modify source files, and has no authority over live forecasts.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from teams import TEAM_ABBR, TEAM_ALIASES, TEAM_ESPN_ID

ET = ZoneInfo("America/New_York")
ID_NAMESPACE = "ESPN_ATHLETE"
RECENT_HISTORY_DAYS = 21  # Review band, not an availability or eligibility threshold.
ROSTER_MAX_AGE = timedelta(hours=24)
TRANSACTION_MAX_AGE = timedelta(days=7)
ABBR = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}
# Observed non-franchise All-Star teams in the two historical hoopR archives.
EXHIBITION = {("Team Chuck Team Chuck", "CHK"), ("Team Shaq Team Shaq", "SHQ"),
              ("Team Kenny Team Kenny", "KEN"), ("Team Candace Team Candace", "CAN"),
              ("Team Stripes Team Stripes", "STRIPES"), ("Team Stars Team Stars", "STARS"),
              ("World World", "WORLD")}
CURRENT = {"game_date", "team_location", "team_name", "team_abbr", "player_id", "player_name", "source"}
HOOPR = {"game_date", "team_location", "team_name", "team_abbreviation", "athlete_id", "athlete_display_name"}
EVIDENCE = {"kind", "observed_at", "effective_at", "team", "previous_team", "player", "player_id",
            "id_namespace", "source"}
INJURY = {"game_date", "team", "player", "player_id", "source", "scraped_at"}


class RegistryError(ValueError):
    pass


def v(row, key):
    return str(row.get(key) or "").strip()


def name_key(name):
    return "".join(c for c in unicodedata.normalize("NFKD", name).casefold() if c.isalnum())


def team(value):
    if value not in TEAM_ALIASES:
        raise RegistryError(f"Unrecognized team: {value!r}")
    return TEAM_ALIASES[value]


def athlete_id(value):
    if not re.fullmatch(r"[1-9][0-9]*", value):
        raise RegistryError("Invalid ESPN athlete ID")
    return value


def stamp(value):
    try:
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if d.utcoffset() is not None:
            return d
    except (ValueError, AttributeError):
        pass
    raise RegistryError("Explicit timezone required")


def day(value):
    try:
        d = date.fromisoformat(value)
        if d.isoformat() == value:
            return d
    except (ValueError, TypeError):
        pass
    raise RegistryError("Expected ISO slate/game date")


@dataclass(frozen=True)
class BoxIdentity:
    name: str
    player_id: str
    team: str
    game_date: date
    source: str


@dataclass(frozen=True)
class IdentitySeed:
    """Name and ID from an operator-supplied source; never a team assertion."""
    name: str
    player_id: str
    source: str


@dataclass(frozen=True)
class TeamEvidence:
    name: str
    player_id: str | None
    team: str
    previous_team: str | None
    kind: str
    observed_at: datetime
    effective_at: datetime
    source: str
    roster_status: str | None = None


def history_rows(rows, cutoff, *, hoopr=False):
    """HoopR input is specifically the repo's ESPN athlete box-score dataset.

    Both sources establish historical identity, not current team membership.
    Historical archives may have been reconstructed; capture-as-of is unverified.
    """
    result = []
    fields = HOOPR if hoopr else CURRENT
    for r in rows:
        if not fields <= r.keys():
            raise RegistryError("Unexpected history schema")
        if not hoopr and v(r, "source") != "espn_api":
            continue
        d = day(v(r, "game_date"))
        if d >= cutoff:
            continue
        raw_team = f"{v(r, 'team_location')} {v(r, 'team_name')}"
        abbr = v(r, "team_abbreviation" if hoopr else "team_abbr")
        if hoopr and (raw_team, abbr) in EXHIBITION:
            continue
        t = team(raw_team)
        if ABBR.get(abbr, abbr) != TEAM_ABBR[t]:
            raise RegistryError("History team abbreviation conflict")
        n = v(r, "athlete_display_name" if hoopr else "player_name")
        raw_id = v(r, "athlete_id" if hoopr else "player_id")
        # Some historical hoopR box rows are team-total/placeholders with neither
        # athlete name nor ID. They provide no identity evidence.
        if hoopr and not n and not raw_id:
            continue
        if not name_key(n):
            raise RegistryError("Missing historical player name")
        pid = athlete_id(raw_id)
        result.append(BoxIdentity(n, pid, t, d, "hoopr_espn" if hoopr else "espn_api"))
    return result


def evidence_rows(rows, as_of):
    """Reviewed, locally supplied roster/transaction assertions; no authentication claim."""
    result, excluded = [], 0
    for r in rows:
        if not EVIDENCE <= r.keys():
            raise RegistryError("Unexpected team evidence schema")
        observed, effective = stamp(v(r, "observed_at")), stamp(v(r, "effective_at"))
        kind = v(r, "kind")
        if kind not in {"ROSTER", "ROSTER_SNAPSHOT", "TRANSACTION"} or effective > observed:
            raise RegistryError("Invalid evidence kind or time order")
        if kind == "ROSTER" and effective != observed:
            raise RegistryError("Roster assertion timestamp must be observation time")
        if observed > as_of or as_of - effective > (ROSTER_MAX_AGE if kind in {"ROSTER", "ROSTER_SNAPSHOT"} else TRANSACTION_MAX_AGE):
            excluded += 1
            continue
        t = team(v(r, "team"))
        prev = team(v(r, "previous_team")) if v(r, "previous_team") else None
        if kind == "TRANSACTION" and (not prev or prev == t):
            raise RegistryError("Transaction needs distinct prior and destination teams")
        if kind in {"ROSTER", "ROSTER_SNAPSHOT"} and prev:
            raise RegistryError("Roster assertions cannot specify a transfer")
        n, raw_id, namespace, source = (v(r, k) for k in ("player", "player_id", "id_namespace", "source"))
        if not name_key(n) or not source or (raw_id and namespace != ID_NAMESPACE) or (not raw_id and namespace):
            raise RegistryError("Missing evidence provenance/name or wrong ID namespace")
        pid = athlete_id(raw_id) if raw_id else None
        result.append(TeamEvidence(n, pid, t, prev, kind, observed, effective, source, v(r, "roster_status") or None))
    return result, excluded


def roster_payload_rows(payload, *, team_id, observed_at, source, expected_season):
    """Adapter for an operator-supplied ESPN team roster JSON (flat athletes list).

    Source URL/team association must be captured by the operator. The JSON does
    not independently authenticate that association. Reject unsupported shapes.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("season"), dict):
        raise RegistryError("Roster payload lacks season metadata")
    if str(payload["season"].get("year")) != str(expected_season):
        raise RegistryError("Roster payload season mismatch")
    matches = [t for t, id_ in TEAM_ESPN_ID.items() if str(id_) == str(team_id)]
    athletes = payload.get("athletes")
    if len(matches) != 1 or not isinstance(athletes, list) or not athletes:
        raise RegistryError("Unknown team or empty/unsupported roster")
    t = matches[0]
    supplied_team = payload.get("team")
    if supplied_team is not None and (not isinstance(supplied_team, dict) or str(supplied_team.get("id")) != str(team_id)):
        raise RegistryError("Roster team ID conflicts with capture metadata")
    if not source or not isinstance(source, str):
        raise RegistryError("Roster requires provenance")
    time = stamp(observed_at).isoformat()
    result, ids, names = [], set(), set()
    for r in athletes:
        if not isinstance(r, dict):
            raise RegistryError("Unsupported athlete record")
        pid = athlete_id(v(r, "id"))
        n = v(r, "displayName") or v(r, "fullName")
        key = name_key(n)
        if not key or pid in ids or key in names:
            raise RegistryError("Duplicate or incomplete roster athlete")
        ids.add(pid)
        names.add(key)
        status = r.get("status")
        roster_status = (v(status, "name") or v(status, "type")) if isinstance(status, dict) else ""
        result.append({"kind": "ROSTER", "observed_at": time, "effective_at": time,
                       "team": t, "previous_team": "", "player": n, "player_id": pid,
                       "id_namespace": ID_NAMESPACE, "source": source, "roster_status": roster_status})
    return result


class Registry:
    def __init__(self, history, evidence, cutoff, identity_seeds=()):
        self.cutoff = cutoff
        self.names = defaultdict(set)
        self.displays = defaultdict(set)
        self.boxes = defaultdict(list)
        self.assertions = defaultdict(list)
        self.evidence_by_id = defaultdict(list)
        self.seed_sources = defaultdict(set)
        self.seed_names_by_id = defaultdict(set)
        for r in identity_seeds:
            key = name_key(r.name)
            if not key or not r.source:
                raise RegistryError("Invalid identity seed")
            pid = athlete_id(r.player_id)
            self.names[key].add(pid)
            self.displays[key].add(r.name)
            self.seed_sources[(key, pid)].add(r.source)
            self.seed_names_by_id[pid].add(key)
        for r in history:
            key = name_key(r.name)
            self.names[key].add(r.player_id)
            self.displays[key].add(r.name)
            self.boxes[r.player_id].append(r)
        for r in evidence:
            key = name_key(r.name)
            self.displays[key].add(r.name)
            self.assertions[key].append(r)
            if r.player_id:
                self.names[key].add(r.player_id)
                self.evidence_by_id[r.player_id].append(r)

    def lookup(self, name):
        key = name_key(name)
        ids = self.names.get(key, set())
        out = {"name": name, "player_id": None, "id_namespace": ID_NAMESPACE, "id_evidence": None,
               "id_source": None, "team_candidate": None, "team_evidence": None, "team_source": None,
               "latest_box_date": None, "latest_box_team": None, "roster_status": None, "membership_verified": False,
               "model_override": False}
        if not key or len(ids) > 1:
            return {**out, "resolution": "AMBIGUOUS_OR_MISSING_NAME"}
        pid = next(iter(ids)) if ids else None
        boxes = self.boxes.get(pid, [])
        latest = max((r.game_date for r in boxes), default=None)
        latest_rows = [r for r in boxes if r.game_date == latest]
        teams = {r.team for r in latest_rows}
        latest_team = next(iter(teams)) if len(teams) == 1 else None
        if latest:
            out.update(latest_box_date=latest.isoformat(), latest_box_team=latest_team)
        assertions = list(set(self.assertions.get(key, []) + self.evidence_by_id.get(pid, [])))
        if pid:
            supplied_names = {name_key(r.name) for r in self.evidence_by_id.get(pid, [])}
            prior_names = {name_key(r.name) for r in boxes}
            if (prior_names and supplied_names - prior_names) or (not prior_names and len(supplied_names) > 1):
                return {**out, "resolution": "SUPPLIED_ID_NAME_CONFLICT"}
            seed_names = self.seed_names_by_id.get(pid, set())
            if (prior_names and seed_names - prior_names) or (not prior_names and len(seed_names | supplied_names) > 1):
                return {**out, "resolution": "SEED_ID_NAME_CONFLICT"}
        # A roster ID may identify an alias explicitly; no suffix stripping/fuzzy name matching.
        direct_id = any(r.player_id == pid and pid for r in assertions)
        if pid:
            old_sources = {r.source for r in boxes if name_key(r.name) == key}
            seed_sources = self.seed_sources.get((key, pid), set())
            direct_sources = {r.source for r in assertions if r.player_id == pid}
            id_evidence = "SUPPLIED_ESPN_ID" if direct_id else (
                "HISTORICAL_ESPN_ID" if old_sources else "ROSTER_SEED_ESPN_ID")
            out.update(player_id=pid, id_evidence=id_evidence,
                       id_source=sorted(old_sources | seed_sources | direct_sources))
        if assertions:
            latest_time = max(r.effective_at for r in assertions)
            newest = [r for r in assertions if r.effective_at == latest_time]
            if len({r.team for r in newest}) != 1 or len(teams) > 1:
                return {**out, "resolution": "TEAM_EVIDENCE_CONFLICT"}
            chosen_team = newest[0].team
            if latest and latest >= latest_time.astimezone(ET).date() and latest_team != chosen_team:
                return {**out, "resolution": "TEAM_EVIDENCE_CONFLICT"}
            # A transaction must agree with the last known pre-transfer box team, if any,
            # or an earlier supplied assertion; do not chain an inconsistent transfer.
            for r in newest:
                if r.kind == "TRANSACTION" and latest_team and latest < r.effective_at.astimezone(ET).date():
                    older = [e for e in assertions if e.effective_at < r.effective_at]
                    before = max((e.effective_at for e in older), default=None)
                    prior = {e.team for e in older if e.effective_at == before} if before else {latest_team}
                    if prior != {r.previous_team}:
                        return {**out, "resolution": "TRANSACTION_PRIOR_TEAM_CONFLICT"}
            roster_statuses = {r.roster_status for r in newest if r.roster_status}
            out.update(team_candidate=chosen_team, team_evidence="+".join(sorted({r.kind for r in newest})),
                       roster_status=next(iter(roster_statuses)) if len(roster_statuses) == 1 else None,
                       team_source=sorted({r.source for r in newest}),
                       team_effective_at=latest_time.isoformat(),
                       team_observed_at=max(r.observed_at for r in newest).isoformat())
            return {**out, "resolution": "REVIEWED_TEAM_AND_ID_CANDIDATE" if pid else "REVIEWED_TEAM_ONLY"}
        if not pid:
            return {**out, "resolution": "UNMATCHED"}
        if not boxes:
            return {**out, "resolution": "ID_ONLY_SEED"}
        if len(teams) != 1 or len({name_key(r.name) for r in latest_rows}) != 1:
            return {**out, "resolution": "AMBIGUOUS_LATEST_BOX"}
        band = "RECENT_HISTORY" if (self.cutoff - latest).days <= RECENT_HISTORY_DAYS else "STALE_HISTORY"
        return {**out, "team_candidate": latest_team, "team_evidence": band,
                "team_source": sorted({r.source for r in latest_rows}), "resolution": band + "_CANDIDATE"}

    def index(self):
        """Reusable normalized-name registry; aliases can refer to the same ESPN ID."""
        return {key: self.lookup(sorted(names)[0]) for key, names in sorted(self.displays.items())}


def enrich(registry, injuries, slate, as_of):
    """Keep original row untouched; append advisory candidate fields only."""
    out = []
    for r in injuries:
        if v(r, "game_date") != slate.isoformat():
            raise RegistryError("Injury file contains a different slate")
        if stamp(v(r, "scraped_at")) > as_of:
            raise RegistryError("Injury row captured after audit cutoff")
        hit = registry.lookup(v(r, "player"))
        raw_team, raw_id = v(r, "team"), v(r, "player_id")
        # Do not use an existing raw ID from unknown namespaces or overwrite contradictions.
        conflict = False
        if raw_team:
            try:
                conflict = hit["team_candidate"] is not None and team(raw_team) != hit["team_candidate"]
            except RegistryError:
                conflict = True
        if raw_id:
            try:
                valid = athlete_id(raw_id)
                conflict |= hit["player_id"] is not None and valid != hit["player_id"]
            except RegistryError:
                conflict = True
        if conflict:
            hit = {**hit, "player_id": None, "team_candidate": None, "resolution": "RAW_IDENTITY_CONFLICT"}
        out.append({"original": dict(r), "identity": hit})
    return out


def audit(current, hoopr, evidence, injuries, slate, as_of, identity_seeds=()):
    if as_of.astimezone(ET).date() != slate:
        raise RegistryError("Audit cutoff must be on the requested Eastern slate date")
    cutoff = slate
    history = history_rows(current, cutoff) + history_rows(hoopr, cutoff, hoopr=True)
    assertions, excluded = evidence_rows(evidence, as_of)
    registry = Registry(history, assertions, cutoff, identity_seeds)
    rows = enrich(registry, injuries, slate, as_of)
    hits = [r["identity"] for r in rows]
    index = registry.index()
    return {"schema": "player_registry_shadow_v1", "slate_date": slate.isoformat(),
            "as_of": as_of.isoformat(), "history_date_cutoff_exclusive": cutoff.isoformat(),
            "mode": "OFFLINE_ADVISORY", "model_override": False,
            "history_capture_provenance_verified": False, "roster_coverage_verified": False,
            "history_rows": len(history),
            "hoopr_nonplayer_rows_excluded": sum(day(v(r, "game_date")) < cutoff and not v(r, "athlete_display_name") and not v(r, "athlete_id") for r in hoopr),
            "hoopr_exhibition_rows_excluded": sum(day(v(r, "game_date")) < cutoff and (f"{v(r, 'team_location')} {v(r, 'team_name')}", v(r, "team_abbreviation")) in EXHIBITION for r in hoopr),
            "evidence_rows": len(assertions), "excluded_evidence_rows": excluded,
            "teams_with_any_roster_assertions": len({r.team for r in assertions if r.kind in {"ROSTER", "ROSTER_SNAPSHOT"}}),
            "registry_names": len(index), "registry_unique_candidate_ids": len({r["player_id"] for r in index.values() if r["player_id"]}),
            "injury_rows": len(rows),
            "candidate_team_rows": sum(bool(r["team_candidate"]) for r in hits),
            "candidate_id_rows": sum(bool(r["player_id"]) for r in hits),
            "candidate_both_rows": sum(bool(r["team_candidate"] and r["player_id"]) for r in hits),
            "resolution_counts": dict(Counter(r["resolution"] for r in hits)),
            "registry": index, "enriched_injury_rows": rows}


def load_csv(path, required):
    data = path.read_bytes()
    reader = csv.DictReader(io.StringIO(data.decode("utf-8")))
    if not reader.fieldnames or not required <= set(reader.fieldnames):
        raise RegistryError(f"Unexpected schema in {path.name}")
    return list(reader), hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slate-date", required=True)
    parser.add_argument("--as-of", required=True, help="Explicit advisory audit cutoff with UTC offset")
    parser.add_argument("--current-box", type=Path, required=True)
    parser.add_argument("--hoopr-box", type=Path, action="append", default=[])
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--roster-bundle", type=Path, help="Local JSON captures of ESPN roster payloads")
    parser.add_argument("--injuries", type=Path, required=True)
    args = parser.parse_args()
    try:
        current, ch = load_csv(args.current_box, CURRENT)
        old, prior_hashes = [], []
        for path in args.hoopr_box:
            rows, h = load_csv(path, HOOPR)
            old.extend(rows)
            prior_hashes.append(h)
        ev, eh = load_csv(args.evidence, EVIDENCE) if args.evidence else ([], None)
        target = day(args.slate_date)
        bundle_hash = None
        if args.roster_bundle:
            raw = args.roster_bundle.read_bytes()
            bundle_hash = hashlib.sha256(raw).hexdigest()
            bundle = json.loads(raw)
            if not isinstance(bundle, dict) or not isinstance(bundle.get("captures"), list) or not bundle["captures"]:
                raise RegistryError("Expected nonempty roster captures list")
            for c in bundle["captures"]:
                if not isinstance(c, dict) or not {"team_id", "observed_at", "source", "payload"} <= c.keys():
                    raise RegistryError("Roster capture missing metadata or payload")
                ev.extend(roster_payload_rows(c["payload"], team_id=c["team_id"],
                                              observed_at=c["observed_at"], source=c["source"],
                                              expected_season=target.year + (target.month >= 7)))
        injuries, ih = load_csv(args.injuries, INJURY)
        result = audit(current, old, ev, injuries, target, stamp(args.as_of))
        result["input_hashes"] = {"current_box": ch, "hoopr_boxes": prior_hashes,
                                  "team_evidence": eh, "roster_bundle": bundle_hash, "injuries": ih}
    except (RegistryError, OSError, csv.Error, UnicodeError, json.JSONDecodeError, TypeError) as exc:
        parser.exit(2, f"Registry rejected: {exc}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
