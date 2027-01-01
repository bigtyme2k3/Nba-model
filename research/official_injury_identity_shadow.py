"""Local injury-report identity audit; does not assert current roster from game logs.

The model's player_id in espn_api box scores is an ESPN athlete ID, not an NBA
player ID. Keep historical candidates and exact provided roster snapshot matches
separate. No collectors, model overrides, or production writes.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable

from research.official_injury_report_shadow import ET, ReportError, _key, parse_pdf
from teams import TEAM_ABBR, TEAM_ALIASES

NAMESPACE = "ESPN_ATHLETE"
RECENT_DAYS = 21  # Research display band only, NOT an availability/eligibility gate.
MAX_ROSTER_AGE = timedelta(hours=24)
HISTORY_FIELDS = {"game_date", "team", "player", "player_id", "source"}
RAW_BOX_FIELDS = {"game_date", "team_location", "team_name", "team_abbr", "player_name",
                  "player_id", "source", "did_not_play"}
ESPN_ABBR = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}
ROSTER_FIELDS = {"snapshot_at", "team", "player", "player_id", "id_namespace", "source"}


class IdentityError(ReportError):
    """Evidence input cannot safely support the identity audit."""


@dataclass(frozen=True)
class HistoryRow:
    day: date
    team: str
    name: str
    id: str
    listing: str


@dataclass(frozen=True)
class RosterRow:
    team: str
    name: str
    id: str


@dataclass
class RosterSnapshot:
    captured: datetime
    source: str
    rows: list[RosterRow]


def _v(row: dict, key: str) -> str:
    return str(row.get(key) or "").strip()


def _day(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError()
        return parsed
    except ValueError as exc:
        raise IdentityError(f"Invalid ISO game date: {value!r}") from exc


def _instant(value: str) -> datetime:
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.utcoffset() is None:
            raise ValueError()
        return stamp
    except ValueError as exc:
        raise IdentityError("Timestamp requires an explicit UTC offset") from exc


def _canonical(value: str) -> str:
    # Exact canonical/known alias only; never guess from substring or location.
    team = TEAM_ALIASES.get(value, "")
    if not team:
        raise IdentityError(f"Unknown team: {value!r}")
    return team


def _id(value: str) -> str:
    if not re.fullmatch(r"[1-9][0-9]*", value):
        raise IdentityError("Missing or invalid ESPN athlete ID")
    return value


def _name(value: str) -> str:
    if not value or not _key(value):
        raise IdentityError("Missing player name")
    return value


def _season_start(cutoff: date) -> date:
    # Match repository season start-year convention (July through following June).
    return date(cutoff.year if cutoff.month >= 7 else cutoff.year - 1, 7, 1)


def load_history(rows: Iterable[dict], earliest: date, latest: date) -> list[HistoryRow]:
    """Source-tagged ESPN rows in prior season/date window, including raw DNP listings."""
    result = []
    for row in rows:
        raw = RAW_BOX_FIELDS <= row.keys()
        if not raw and not HISTORY_FIELDS <= row.keys():
            raise IdentityError("Expected processed player logs or raw ESPN box-score fields")
        if _v(row, "source") != "espn_api":
            continue
        day = _day(_v(row, "game_date"))
        if earliest <= day < latest:
            if raw:
                team = _canonical(f"{_v(row, 'team_location')} {_v(row, 'team_name')}")
                player = _name(_v(row, "player_name"))
            else:
                team = _canonical(_v(row, "team"))
                player = _name(_v(row, "player"))
            abbr = _v(row, "team_abbr")
            if abbr and ESPN_ABBR.get(abbr, abbr) != TEAM_ABBR[team]:
                raise IdentityError("Box score team abbreviation disagrees with team name")
            dnp = _v(row, "did_not_play").casefold()
            listing = {"true": "DNP_LISTED", "false": "NOT_MARKED_DNP"}.get(dnp, "BOX_LISTED")
            result.append(HistoryRow(day, team, player, _id(_v(row, "player_id")), listing))
    return result


def load_roster(rows: Iterable[dict], published: datetime) -> RosterSnapshot:
    """One locally supplied coherent, timestamped ESPN roster snapshot.

    This checks content and timing, not authenticity or full provider coverage.
    A future, stale, mixed-version, wrong-namespace, or malformed snapshot rejects.
    """
    result = []
    times = set()
    sources = set()
    for row in rows:
        if not ROSTER_FIELDS <= row.keys():
            raise IdentityError("Roster CSV missing required fields")
        if _v(row, "id_namespace") != NAMESPACE:
            raise IdentityError("Only explicit ESPN_ATHLETE IDs supported; NBA IDs are not interchangeable")
        time = _instant(_v(row, "snapshot_at"))
        if not 0 <= (published - time).total_seconds() <= MAX_ROSTER_AGE.total_seconds():
            raise IdentityError("Roster snapshot is future-dated or more than 24 hours before report")
        source = _v(row, "source")
        if not source:
            raise IdentityError("Roster snapshot needs source provenance")
        times.add(time)
        sources.add(source)
        result.append(RosterRow(_canonical(_v(row, "team")), _name(_v(row, "player")),
                                _id(_v(row, "player_id"))))
    if not result or len(times) != 1 or len(sources) != 1:
        raise IdentityError("Expected one nonempty roster snapshot with one timestamp and source")
    return RosterSnapshot(times.pop(), sources.pop(), result)


class HistoryIndex:
    def __init__(self, history: list[HistoryRow], cutoff: date):
        self.cutoff = cutoff
        self.by_name: dict[str, set[str]] = defaultdict(set)
        self.by_id: dict[str, list[HistoryRow]] = defaultdict(list)
        for row in history:
            if _season_start(cutoff) <= row.day < cutoff:
                self.by_name[_key(row.name)].add(row.id)
                self.by_id[row.id].append(row)

    def candidate(self, name: str, team: str) -> dict:
        ids = self.by_name[_key(name)]
        base = {"history_status": "NO_PRIOR_NAME", "candidate_espn_id": None,
                "history_name_espn_id": None, "latest_box_date": None, "latest_box_team": None,
                "latest_box_listing": None, "days_since_box": None}
        if not ids:
            return base
        if len(ids) != 1:
            return {**base, "history_status": "AMBIGUOUS_NAME_IDS"}
        player_id = next(iter(ids))
        entries = self.by_id[player_id]
        latest = max(r.day for r in entries)
        recent = [r for r in entries if r.day == latest]
        teams = {r.team for r in recent}
        names = {_key(r.name) for r in recent}
        age = (self.cutoff - latest).days
        listings = {r.listing for r in recent}
        base.update(history_name_espn_id=player_id, latest_box_date=latest.isoformat(), days_since_box=age,
                    latest_box_listing=next(iter(listings)) if len(listings) == 1 else "MIXED_BOX_LISTING")
        if len(teams) != 1 or names != {_key(name)}:
            return {**base, "history_status": "AMBIGUOUS_LATEST_BOX_IDENTITY"}
        latest_team = next(iter(teams))
        base["latest_box_team"] = latest_team
        if latest_team != team:
            return {**base, "history_status": "LATEST_BOX_OTHER_TEAM"}
        return {**base, "history_status": "RECENT_PRIOR_BOX_CANDIDATE" if age <= RECENT_DAYS else "STALE_PRIOR_BOX_CANDIDATE",
                "candidate_espn_id": player_id}


class RosterIndex:
    def __init__(self, snapshot: RosterSnapshot):
        self.by_team_name: dict[tuple[str, str], list[RosterRow]] = defaultdict(list)
        self.by_name: dict[str, list[RosterRow]] = defaultdict(list)
        self.by_id: dict[str, list[RosterRow]] = defaultdict(list)
        for row in snapshot.rows:
            self.by_team_name[(row.team, _key(row.name))].append(row)
            self.by_name[_key(row.name)].append(row)
            self.by_id[row.id].append(row)

    def match(self, name: str, team: str, history: dict) -> tuple[str, str | None]:
        matches = self.by_team_name[(team, _key(name))]
        if not matches:
            return ("ROSTER_OTHER_TEAM" if self.by_name[_key(name)] else "NOT_LISTED_IN_ROSTER", None)
        if len(matches) != 1 or len(self.by_id[matches[0].id]) != 1:
            return ("AMBIGUOUS_ROSTER_IDENTITY", None)
        player_id = matches[0].id
        # Strong conflicting evidence in the same namespace needs a manual review.
        if history["history_name_espn_id"] and history["history_name_espn_id"] != player_id:
            return ("ROSTER_HISTORY_ID_CONFLICT", None)
        return ("EXACT_DATED_ROSTER_MATCH", player_id)


def audit_identity(report: dict, history_rows: Iterable[dict] | None = None,
                   roster_rows: Iterable[dict] | None = None) -> dict:
    published = _instant(report["published_at_et"]).astimezone(ET)
    if not report["sections"]:
        raise IdentityError("Report contains no team sections")
    cutoffs = {min(_day(s["game_date"]), published.date()) for s in report["sections"]}
    history = load_history(history_rows, min(_season_start(d) for d in cutoffs), max(cutoffs)) if history_rows is not None else []
    indexes = {d: HistoryIndex(history, d) for d in cutoffs}
    snapshot = load_roster(roster_rows, published) if roster_rows is not None else None
    roster = RosterIndex(snapshot) if snapshot else None
    entries = []
    for s in report["sections"]:
        cutoff = min(_day(s["game_date"]), published.date())
        for p in s["players"]:
            if snapshot and snapshot.captured.astimezone(ET).date() > _day(s["game_date"]):
                roster_status, roster_id = "ROSTER_AFTER_GAME_DATE", None
            else:
                roster_status, roster_id = "NO_ROSTER_SNAPSHOT", None
            hist = indexes[cutoff].candidate(p["name"], s["team"])
            if roster is not None and roster_status == "NO_ROSTER_SNAPSHOT":
                roster_status, roster_id = roster.match(p["name"], s["team"], hist)
            entries.append({
                "game_date": s["game_date"],
                "matchup": s["matchup"],
                "team": s["team"],
                "name": p["name"],
                "report_status": p["status"],
                "prior_box_date_cutoff_exclusive": cutoff.isoformat(),
                **hist,
                "roster_status": roster_status,
                "roster_espn_id": roster_id,
                "id_namespace": NAMESPACE,
                "current_membership_verified": False,
                "model_override": False,
            })
    by_slate = {}
    for day in sorted({s["game_date"] for s in report["sections"]}):
        rows = [r for r in entries if r["game_date"] == day]
        by_slate[day] = {
            "player_rows": len(rows),
            "history_counts": dict(Counter(r["history_status"] for r in rows)),
            "roster_counts": dict(Counter(r["roster_status"] for r in rows)),
        }
    return {
        "schema": "official_injury_identity_shadow_v1",
        "mode": "OFFLINE_RESEARCH_ONLY",
        "model_override": False,
        "id_namespace": NAMESPACE,
        "report_published_at_et": published.isoformat(),
        "report_sha256": report.get("input_sha256"),
        "history_source": "espn_api" if history_rows is not None else None,
        "history_rows_in_prior_window": len(history),
        "history_asof_capture_verified": False,
        "recent_candidate_band_days": RECENT_DAYS,
        "roster_snapshot": {"captured_at": snapshot.captured.isoformat(), "source": snapshot.source,
                            "rows": len(snapshot.rows), "source_authentication": "NOT_PERFORMED",
                            "coverage_verified": False} if snapshot else None,
        "by_slate": by_slate,
        "rows": entries,
    }


def _csv_input(path: Path, *allowed_fields: set[str]):
    # Read and hash the same bytes, do not rely on an unstamped file mtime.
    data = path.read_bytes()
    reader = csv.DictReader(io.TextIOWrapper(io.BytesIO(data), encoding="utf-8", newline=""))
    if not reader.fieldnames or not any(fields <= set(reader.fieldnames) for fields in allowed_fields):
        raise IdentityError(f"Incompatible CSV schema: {path.name}")
    return reader, hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, required=True, help="Authorized local report PDF")
    parser.add_argument("--player-logs", type=Path, help="Local processed player_logs.csv or raw ESPN current-season player box CSV (preferred; includes DNP entries)")
    parser.add_argument("--roster-snapshot", type=Path,
                        help="Optional local CSV containing one timestamped, source-labelled ESPN roster")
    args = parser.parse_args()
    if not (args.player_logs or args.roster_snapshot):
        parser.error("Supply --player-logs and/or --roster-snapshot")
    try:
        report = parse_pdf(args.pdf)
        history, history_hash = _csv_input(args.player_logs, HISTORY_FIELDS, RAW_BOX_FIELDS) if args.player_logs else (None, None)
        roster, roster_hash = _csv_input(args.roster_snapshot, ROSTER_FIELDS) if args.roster_snapshot else (None, None)
        audit = audit_identity(report, history, roster)
        audit["input_hashes"] = {"player_logs_sha256": history_hash, "roster_sha256": roster_hash}
    except (ReportError, OSError, csv.Error) as exc:
        parser.exit(2, f"Identity audit rejected: {exc}\n")
    print(json.dumps(audit, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
