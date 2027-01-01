"""Offline, advisory NBA injury report layout prototype.

No HTTP, model imports, or production writes. Inputs must be locally supplied,
lawfully usable copies. The PDF contains names, not stable player IDs.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from teams import TEAM_ABBR, TEAM_ALIASES

ET = ZoneInfo("America/New_York")
STATUS = {"OUT", "DOUBTFUL", "QUESTIONABLE", "PROBABLE", "AVAILABLE"}
ESPN_STATUS = {**{s: s for s in STATUS}, "DAY-TO-DAY": "QUESTIONABLE"}
HEADER = re.compile(r"^Injury Report:\s*(\d{2}/\d{2}/\d{2})\s+(\d{1,2}:\d{2}\s+[AP]M)$")
FOOTER = re.compile(r"^Page\s+(\d+)\s+of\s+(\d+)$")
MATCHUP = re.compile(r"^([A-Z]{2,3})\s*@\s*([A-Z]{2,3})$")
TIP = re.compile(r"^\d{1,2}:\d{2}\s*\(ET\)$")
# Screenshot-derived layout: left boundaries just before each printed column.
# Layout is intentionally narrow; a different PDF edition must be reviewed.
COLUMN_STARTS = (0.0, .118, .211, .293, .489, .684, .777, 1.01)
HEADER_CELLS = (
    {"", "game", "date", "game date"},
    {"", "game", "time", "game time", "time (et)", "game time (et)"},
    {"", "matchup"},
    {"", "team"},
    {"", "player", "name", "player name"},
    {"", "current", "status", "current status"},
    {"", "reason", "injury/illness", "injury/illness / reason"},
)


class ReportError(ValueError):
    """Report cannot be safely interpreted by this layout prototype."""


@dataclass(frozen=True)
class LayoutPage:
    number: int
    total: int
    published: str
    rows: list[tuple[str, ...]]


@dataclass
class Player:
    name: str
    reported_name: str
    status: str
    reason: str
    page: int
    player_id: None = None


@dataclass
class TeamReport:
    game_date: str
    matchup: str
    tip_label_et: str
    team: str
    team_abbr: str
    page: int
    submission: str = "LISTED"
    players: list[Player] = field(default_factory=list)


def _key(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", value).casefold() if c.isalnum())


def _name(value: str) -> str:
    last, comma, first = value.partition(",")
    if not comma or not first.strip() or not last.strip() or "," in first:
        raise ReportError(f"Unsupported player name format: {value!r}")
    return f"{first.strip()} {last.strip()}"


def _timestamp(value: str) -> datetime:
    match = HEADER.fullmatch(value.strip())
    if not match:
        raise ReportError(f"Invalid report heading: {value!r}")
    return datetime.strptime(" ".join(match.groups()), "%m/%d/%y %I:%M %p").replace(tzinfo=ET)


def _team(value: str) -> str:
    return TEAM_ALIASES.get(value.strip(), "")


def parse_layout_pages(pages: list[LayoutPage]) -> dict:
    """Parse all consecutive numbered pages; never emit partial results."""
    if not pages:
        raise ReportError("No pages")
    total = pages[0].total
    published = _timestamp(pages[0].published)
    if len(pages) != total:
        raise ReportError("Missing report pages")
    current_date = current_tip = current_match = None
    current: TeamReport | None = None
    previous_player: Player | None = None
    sections: dict[tuple[str, str, str], TeamReport] = {}
    games: dict[tuple[str, str], str] = {}
    labels = set()
    for idx, page in enumerate(pages, 1):
        if page.number != idx or page.total != total or _timestamp(page.published) != published:
            raise ReportError("Inconsistent page numbering or report publication timestamp")
        if not page.rows:
            raise ReportError(f"Page {idx}: no table rows")
        body_seen = False
        for cells in page.rows:
            if len(cells) != 7:
                raise ReportError(f"Page {idx}: invalid column count")
            cells = tuple(" ".join(c.split()) for c in cells)
            if not any(cells):
                continue
            if not body_seen and all(c.casefold() in allowed for c, allowed in zip(cells, HEADER_CELLS)):
                continue
            body_seen = True
            day, tip, matchup, team, player, status, reason = cells
            if day:
                try:
                    parsed_date = datetime.strptime(day, "%m/%d/%Y").date()
                except ValueError as exc:
                    raise ReportError(f"Page {idx}: invalid game date {day!r}") from exc
                if current_date and parsed_date.isoformat() < current_date:
                    raise ReportError("Game dates moved backwards")
                current_date = parsed_date.isoformat()
                current_tip = current_match = current = previous_player = None
            if tip:
                if not TIP.fullmatch(tip):
                    raise ReportError(f"Page {idx}: invalid tip label {tip!r}")
                current_tip = tip
                # A new tip must establish a matchup before a team.
                current_match = current = previous_player = None
            if matchup:
                match = MATCHUP.fullmatch(matchup)
                if not match or match[1] == match[2] or not set(match.groups()) <= set(TEAM_ABBR.values()):
                    raise ReportError(f"Page {idx}: unknown matchup {matchup!r}")
                if current_date is None or current_tip is None:
                    raise ReportError("Matchup has no date or tip context")
                current_match = "@".join(match.groups())
                key = (current_date, current_match)
                if key in games and games[key] != current_tip:
                    raise ReportError("Conflicting tip labels for matchup")
                games[key] = current_tip
                current = previous_player = None
            if team:
                canonical = _team(team)
                if not canonical or current_match is None or current_date is None:
                    raise ReportError(f"Page {idx}: team without valid matchup: {team!r}")
                abbr = TEAM_ABBR[canonical]
                if abbr not in current_match.split("@"):
                    raise ReportError(f"Page {idx}: {canonical} is not in {current_match}")
                key = (current_date, current_match, canonical)
                if key in sections:
                    if current is not sections[key]:
                        raise ReportError(f"Duplicate/discontinuous team section: {key}")
                else:
                    current = sections[key] = TeamReport(current_date, current_match, current_tip, canonical, abbr, idx)
                previous_player = None
            if current is None:
                raise ReportError(f"Page {idx}: row has no team context")
            token = reason.upper()
            if not player and not status and token in {"NOT YET SUBMITTED", "NONE"}:
                if current.players or current.submission != "LISTED":
                    raise ReportError("Conflicting or duplicate submission marker")
                current.submission = "NOT_YET_SUBMITTED" if token == "NOT YET SUBMITTED" else "REPORTED_NONE"
                previous_player = None
                continue
            if player:
                if current.submission != "LISTED" or status.upper() not in STATUS or not reason:
                    raise ReportError(f"Page {idx}: invalid player/status/reason: {player!r}")
                name = _name(player)
                key = (current.game_date, current.matchup, current.team, _key(name))
                if key in labels:
                    raise ReportError(f"Duplicate player in team section: {name}")
                labels.add(key)
                previous_player = Player(name, player, status.upper(), reason, idx)
                current.players.append(previous_player)
            elif reason and not status and not any((day, tip, matchup, team)):
                if previous_player is None or not previous_player.reason:
                    raise ReportError("Orphaned continued injury reason")
                previous_player.reason += " " + reason
            else:
                raise ReportError(f"Page {idx}: incomplete or unsupported row {cells!r}")
        if not body_seen:
            raise ReportError(f"Page {idx}: no body rows")
    for (game_date, matchup), tip in games.items():
        actual = {s.team_abbr for s in sections.values() if (s.game_date, s.matchup) == (game_date, matchup)}
        if actual != set(matchup.split("@")):
            raise ReportError(f"Incomplete team coverage: {game_date} {matchup}")
    if not sections:
        raise ReportError("No team reports")
    if any(s.submission == "LISTED" and not s.players for s in sections.values()):
        raise ReportError("Empty team section")
    return {
        "schema": "official_injury_report_shadow_v1",
        "mode": "OFFLINE_RESEARCH_ONLY",
        "model_override": False,
        "published_at_et": published.isoformat(),
        "publication_timezone_assumption": "America/New_York",
        "pages": total,
        "sections": [asdict(s) for s in sections.values()],
    }


def _lines(words: list[dict], tolerance: float = 2.5) -> list[list[dict]]:
    result: list[list[dict]] = []
    for word in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if not result or abs(word["top"] - result[-1][0]["top"]) > tolerance:
            result.append([word])
        else:
            result[-1].append(word)
    return [sorted(line, key=lambda w: w["x0"]) for line in result]


def _text(words: list[dict]) -> str:
    return " ".join(w["text"] for line in _lines(words) for w in line)


def _extract_page(page) -> LayoutPage:
    # GemBox places spaces geometrically (no literal space glyph). The normal
    # 3-point tolerance merges adjacent words into one, including page footers.
    words = page.extract_words(x_tolerance=1)
    lines = _lines(words)
    headings = [line for line in lines if HEADER.fullmatch(_text(line))]
    footers = [line for line in lines if FOOTER.fullmatch(_text(line))]
    if len(headings) != 1 or len(footers) != 1:
        raise ReportError(f"PDF page {page.page_number}: missing unique heading/footer (not a supported text PDF)")
    footer = FOOTER.fullmatch(_text(footers[0]))
    start = max(w["bottom"] for w in headings[0]) + 1
    end = min(w["top"] for w in footers[0]) - 1
    if start >= end:
        raise ReportError("Invalid report body region")
    # Horizontal rules between entries, spanning player/status/reason, align
    # wrapped text that may sit above/below the player-name baseline.
    bounds = [start, end]
    # The original report uses separate collinear line segments per table cell.
    # Join *only* adjacent segments at the same vertical location, never bridge
    # unrelated cells or a meaningful gap. Full rules in older fixtures still work.
    horizontal = sorted(
        (edge["top"], edge["x0"], edge["x1"]) for edge in page.edges
        if abs(edge["top"] - edge["bottom"]) <= 1
        and start + 1 < edge["top"] < end - 1
    )
    levels: list[list[tuple[float, float, float]]] = []
    for segment in horizontal:
        if not levels or segment[0] - levels[-1][0][0] > .5:
            levels.append([segment])
        else:
            levels[-1].append(segment)
    for level in levels:
        merged: list[list[float]] = []
        for _, left, right in sorted(level, key=lambda e: e[1]):
            if merged and left <= merged[-1][1] + .5:
                merged[-1][1] = max(merged[-1][1], right)
            else:
                merged.append([left, right])
        if any(left <= page.width * .505 and right >= page.width * .95
               for left, right in merged):
            bounds.append(level[0][0])
    bounds = sorted(bounds)
    unique = [bounds[0]]
    for value in bounds[1:]:
        if value - unique[-1] > 1:
            unique.append(value)
    if len(unique) < 3:
        raise ReportError(f"PDF page {page.page_number}: no supported row rules")
    body = [w for w in words if start < (w["top"] + w["bottom"]) / 2 < end]
    if any(w["top"] + 1 < boundary < w["bottom"] - 1
           for w in body for boundary in unique[1:-1]):
        raise ReportError("A table rule crosses text; unsupported row geometry")
    rows = []
    for lo, hi in zip(unique, unique[1:]):
        cells: list[list[dict]] = [[] for _ in range(7)]
        for word in body:
            center = (word["top"] + word["bottom"]) / 2
            if not lo <= center < hi:
                continue
            x = word["x0"] / page.width
            for i, (left, right) in enumerate(zip(COLUMN_STARTS, COLUMN_STARTS[1:])):
                if left <= x < right:
                    cells[i].append(word)
                    break
            else:
                raise ReportError("Word outside expected column layout")
        row = tuple(_text(cell) for cell in cells)
        if any(row):
            rows.append(row)
    return LayoutPage(int(footer[1]), int(footer[2]), _text(headings[0]), rows)


def parse_pdf(path: Path) -> dict:
    """Read local bytes once and hash the exact input; no URL support."""
    try:
        import pdfplumber
    except ImportError as exc:
        raise ReportError("Install research/requirements-injury-report.txt for PDF parsing") from exc
    content = path.read_bytes()
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        result = parse_layout_pages([_extract_page(p) for p in pdf.pages])
    result["input_sha256"] = hashlib.sha256(content).hexdigest()
    return result


def _value(row: dict, key: str) -> str:
    return str(row.get(key) or "").strip()


def _capture_delta_seconds(captured: str | None, published: str) -> float | None:
    """Publication minus scrape time; no assumption for offset-free timestamps."""
    try:
        nba = datetime.fromisoformat(published)
        espn = datetime.fromisoformat(str(captured or "").replace("Z", "+00:00"))
        if nba.tzinfo is None or espn.tzinfo is None:
            return None
        return (nba.astimezone(timezone.utc) - espn.astimezone(timezone.utc)).total_seconds()
    except ValueError:
        return None


def compare_espn(report: dict, espn_rows: list[dict], slate_date: str) -> dict:
    """Advisory comparison, not actual availability grading or an identity join."""
    try:
        canonical_date = date.fromisoformat(slate_date).isoformat()
    except ValueError as exc:
        raise ReportError("Expected ISO slate date") from exc
    if canonical_date != slate_date:
        raise ReportError("Expected ISO slate date")
    sections = [s for s in report["sections"] if s["game_date"] == slate_date]
    if not sections:
        raise ReportError("Requested slate absent from report")
    if any(row.get("game_date") != slate_date for row in espn_rows):
        raise ReportError("ESPN rows do not all belong to requested slate")
    by_name: dict[str, list[dict]] = defaultdict(list)
    nba_names = Counter(_key(p["name"]) for s in sections for p in s["players"])
    for row in espn_rows:
        if _value(row, "player"):
            by_name[_key(_value(row, "player"))].append(row)
    comparisons = []
    for s in sections:
        for p in s["players"]:
            name = _key(p["name"])
            candidates = by_name[name]
            exact = [r for r in candidates if _team(_value(r, "team")) == s["team"]]
            unscoped = [r for r in candidates if not _value(r, "team")]
            matched = None
            if len(exact) == 1 and len(candidates) == 1:
                match = "TEAM_NAME_ONLY"
                matched = exact[0]
            elif len(unscoped) == len(candidates) == nba_names[name] == 1:
                match = "UNSCOPED_NAME_CANDIDATE"
                matched = unscoped[0]
            elif candidates:
                match = "AMBIGUOUS_OR_OTHER_TEAM"
            else:
                match = "NOT_LISTED_IN_ESPN"
            raw = (_value(matched, "status") or None) if matched else None
            captured = (_value(matched, "scraped_at") or None) if matched else None
            normalized = ESPN_STATUS.get(str(raw or "").strip().upper())
            comparison = ("STATUS_AGREES" if normalized == p["status"] else "STATUS_DIFFERS") if normalized else "UNKNOWN"
            comparisons.append({
                "matchup": s["matchup"], "team": s["team"], "player": p["name"], "nba_status": p["status"],
                "espn_reported_status": raw, "espn_status_normalized": normalized,
                "espn_scraped_at": captured,
                "nba_publication_minus_espn_scrape_seconds": _capture_delta_seconds(captured, report["published_at_et"]),
                "espn_player_id": (_value(matched, "player_id") or None) if matched else None,
                "match_quality": match, "comparison": comparison,
                "identity_verified": False, "model_override": False,
            })
    return {
        "slate_date": slate_date,
        "nba_report_published_at_et": report["published_at_et"],
        "comparison_is_retrospective_advisory": True,
        "espn_rows": len(espn_rows),
        "espn_missing_team": sum(not _value(r, "team") for r in espn_rows),
        "espn_missing_player_id": sum(not _value(r, "player_id") for r in espn_rows),
        "team_submission_counts": dict(Counter(s["submission"] for s in sections)),
        "match_quality_counts": dict(Counter(r["match_quality"] for r in comparisons)),
        "comparison_counts": dict(Counter(r["comparison"] for r in comparisons)),
        "rows": comparisons,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, required=True, help="Authorized local PDF (no remote URLs)")
    parser.add_argument("--espn-csv", type=Path, help="Optional local dated ESPN CSV or CSV.GZ")
    parser.add_argument("--slate-date", help="Explicit ISO Eastern slate date for comparison")
    args = parser.parse_args()
    if bool(args.espn_csv) != bool(args.slate_date):
        parser.error("--espn-csv and --slate-date must be supplied together")
    try:
        report = parse_pdf(args.pdf)
        if args.espn_csv:
            opener = gzip.open if args.espn_csv.suffix == ".gz" else open
            with opener(args.espn_csv, "rt", encoding="utf-8", newline="") as fh:
                report["espn_comparison"] = compare_espn(report, list(csv.DictReader(fh)), args.slate_date)
    except (ReportError, OSError) as exc:
        parser.exit(2, f"Report rejected: {exc}\n")
    # stdout only; no files or published artifacts changed.
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
