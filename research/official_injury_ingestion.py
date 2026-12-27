"""Offline research-only parser for official NBA injury-report PDFs.

Optional pdfplumber dependency; no network, file writes or live model imports.
Only use explicitly supplied local PDFs, schedules and optional as-of rosters.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import unicodedata
from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from teams import TEAM_ABBR, TEAM_ALIASES

VERSION = "official-injury-pilot-v1"
ET = ZoneInfo("America/New_York")
UTC = timezone.utc
HOSTS = {"official.nba.com", "ak-static.cms.nba.com"}
STATUSES = {"OUT", "QUESTIONABLE", "DOUBTFUL", "PROBABLE", "AVAILABLE"}
HEADERS = ("Game Date", "Game Time", "Matchup", "Team", "Player Name",
           "Current Status", "Reason")
REPORT = re.compile(r"Injury Report:\s*(\d{2}/\d{2}/\d{2}\s+\d{2}:\d{2}\s+[AP]M)")
PAGE = re.compile(r"Page\s+(\d+)\s+of\s+(\d+)")
FILE = re.compile(r"/referee/injury/Injury-Report_(\d{4}-\d{2}-\d{2})_(\d{2})_(\d{2})([AP]M)\.pdf")
CLOCK = re.compile(r"(\d{1,2}):(\d{2})\s*\(ET\)")
MATCHUP = re.compile(r"([A-Z]{2,3})@([A-Z]{2,3})")
CODES = set(TEAM_ABBR.values())
# The official PDFs contain no space characters; pdfplumber's default x_tolerance (3) merges
# words ("GameDate", "ChicagoBulls", "Page1of8"). 1.5 restores normal word breaks on the
# Nov 20, Nov 26 and Dec 10, 2026 reports.
WORD_X_TOLERANCE = 1.5
ALIASES = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "BRK": "BKN",
           "PHO": "PHX", "WSH": "WAS", "UTAH": "UTA"}


def clean(value):
    return " ".join(str(value or "").split())


def stamp(value):
    x = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if x.tzinfo is None:
        raise ValueError("timestamp must include timezone")
    return x.astimezone(UTC)


def eastern(naive):
    """Reject ambiguous or nonexistent DST wall times rather than guessing."""
    a, b = naive.replace(tzinfo=ET, fold=0), naive.replace(tzinfo=ET, fold=1)
    if a.utcoffset() != b.utcoffset():
        raise ValueError("ambiguous/nonexistent Eastern report timestamp")
    return a.astimezone(UTC)


def report_time(header, url):
    match = REPORT.fullmatch(clean(header))
    u = urlparse(url)
    f = FILE.fullmatch(u.path)
    if not match or u.scheme != "https" or u.netloc not in HOSTS or not f or u.query or u.fragment:
        raise ValueError("invalid official report header or URL")
    dt = datetime.strptime(match[1], "%m/%d/%y %I:%M %p")
    file_dt = datetime.strptime(f"{f[1]} {f[2]}:{f[3]} {f[4]}", "%Y-%m-%d %I:%M %p")
    if dt != file_dt:
        raise ValueError("report header disagrees with URL timestamp")
    return eastern(dt)


def code(value):
    return ALIASES.get(value, value)


def matchup(value):
    m = MATCHUP.fullmatch(clean(value))
    if not m:
        raise ValueError("unrecognized matchup")
    a, b = map(code, m.groups())
    if a == b or a not in CODES or b not in CODES:
        raise ValueError("invalid matchup teams")
    return f"{a}@{b}"


def normalize_name(value):
    return "".join(c for c in unicodedata.normalize("NFKD", clean(value).casefold())
                   if c.isalnum())


def display_name(raw):
    parts = [clean(x) for x in raw.split(",")]
    if len(parts) != 2 or not all(parts):
        raise ValueError("unexpected player name layout")
    return parts[1] + " " + parts[0]


def parse_cells(pages):
    """Parse ordered seven-column cell rows; preserve context across pages."""
    day = clock = game = team = None
    records, groups = [], {}
    seen = set()
    for page_number, cells in enumerate(pages, 1):
        for row in cells:
            if len(row) != 7:
                raise ValueError("expected seven columns")
            d, t, g, tm, name, status, reason = map(clean, row)
            if not any((d, t, g, tm, name, status, reason)):
                continue
            if d:
                day = datetime.strptime(d, "%m/%d/%Y").date().isoformat()
                clock = game = team = None
            if t:
                m = CLOCK.fullmatch(t)
                if not m or not 1 <= int(m[1]) <= 12 or not 0 <= int(m[2]) <= 59:
                    raise ValueError("unexpected game clock")
                clock = f"{int(m[1]):02d}:{m[2]}"
                game = team = None
            if g:
                game = matchup(g)
                team = None
            if tm:
                team = TEAM_ALIASES.get(tm)
                if not team:
                    raise ValueError("unknown report team: " + tm)
            if not all((day, clock, game, team)) or TEAM_ABBR[team] not in game.split("@"):
                raise ValueError("missing or inconsistent game/team context")
            group = (day, game, team)
            prior = groups.get(group)
            if prior and prior["clock_et_raw"] != clock:
                raise ValueError("conflicting game clocks")
            entry = groups.setdefault(group, {"game_date": day, "matchup": game, "team": team,
                                              "clock_et_raw": clock, "submission": None})
            marker = " ".join(x for x in (name, status, reason) if x).upper()
            if marker in {"NOT YET SUBMITTED", "NONE", "NO INJURIES REPORTED"}:
                state = "NOT_YET_SUBMITTED" if marker == "NOT YET SUBMITTED" else "NO_LISTED_PLAYERS"
                if entry["submission"] is not None:
                    raise ValueError("duplicate/conflicting team submission")
                entry["submission"] = state
                continue
            if not name or status.upper() not in STATUSES:
                raise ValueError("unrecognized player/status row")
            if entry["submission"] not in (None, "LISTED_PLAYERS"):
                raise ValueError("player row conflicts with team submission")
            entry["submission"] = "LISTED_PLAYERS"
            full = display_name(name)
            key = (*group, normalize_name(full))
            if key in seen:
                raise ValueError("duplicate player in report group")
            seen.add(key)
            records.append({**{k: entry[k] for k in ("game_date", "matchup", "team", "clock_et_raw")},
                            "player_raw": name, "player": full, "status_raw": status,
                            "status": status.upper(), "reason_raw": reason, "page": page_number})
    if not groups:
        raise ValueError("no recognizable report groups")
    return records, list(groups.values())


def line_text(words):
    """Sort words by visual line, then horizontal position."""
    lines = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if not lines or abs(w["top"] - lines[-1][0]["top"]) > 2.5:
            lines.append([w])
        else:
            lines[-1].append(w)
    return clean(" ".join(" ".join(w["text"] for w in sorted(line, key=lambda x: x["x0"]))
                          for line in lines))


def extract_pdf(blob):
    """Extract row cells using the header anchors and horizontal row separators.

    Current layout only; reject unreadable pages and rows outside the grid.
    Requires optional pdfplumber; no OCR or guessing from flattened text.
    """
    try:
        import pdfplumber
    except ImportError as exc:
        raise RuntimeError("install optional research requirements: pdfplumber") from exc
    pages, headers, anchors, width = [], [], None, None
    with pdfplumber.open(io.BytesIO(blob)) as pdf:
        for i, page in enumerate(pdf.pages, 1):
            words = page.extract_words(x_tolerance=WORD_X_TOLERANCE)
            text = page.extract_text(x_tolerance=WORD_X_TOLERANCE) or ""
            h, p = REPORT.search(text), PAGE.search(text)
            if not h or not p or (int(p[1]), int(p[2])) != (i, len(pdf.pages)):
                raise ValueError(f"page {i}: missing report header/pagination")
            headers.append(h[0])
            title = [w for w in words if w["text"] == "Injury"]
            if not title:
                raise ValueError("missing report title anchor")
            top = min(w["top"] for w in title)
            title_bottom = max(w["bottom"] for w in words if abs(w["top"] - top) <= 3)
            footer = [w for w in words if w["text"] == "Page" and w["top"] > title_bottom]
            if len(footer) != 1:
                raise ValueError("ambiguous page footer")
            bottom = footer[0]["top"]
            starts = [w for w in words if w["text"] == "Matchup" and w["top"] > title_bottom]
            body_top = title_bottom
            if starts:
                if len(starts) != 1:
                    raise ValueError("ambiguous column header")
                y = starts[0]["top"]
                hw = sorted((w for w in words if abs(w["top"] - y) <= 3), key=lambda w: w["x0"])
                if line_text(hw) != " ".join(HEADERS):
                    raise ValueError("unrecognized column headers")
                tokens = [w["text"] for w in hw]
                positions = [0, 2, 4, 5, 6, 8, 10]
                if len(tokens) != 11:
                    raise ValueError("unexpected header tokenization")
                new = [hw[j]["x0"] for j in positions]
                if anchors and any(abs(a-b) > 3 for a,b in zip(anchors, new)):
                    raise ValueError("column layout changed across pages")
                anchors = new
                body_top = max(w["bottom"] for w in hw)
            if anchors is None:
                raise ValueError("first page has no recognized table header")
            if width is not None and abs(width - page.width) > 2:
                raise ValueError("page width changed")
            width = page.width
            body = [w for w in words if w["top"] >= body_top - .2 and
                    w["bottom"] < bottom and w not in (hw if starts else [])]
            # Header/title words that are on the same band are excluded above.
            # Horizontal rules span at least the reason column.
            edges = sorted(float(e["top"]) for e in page.edges
                           if e.get("orientation") == "h" and
                           body_top < e["top"] < bottom and
                           e["x0"] <= anchors[-1]+4 and e["x1"] >= page.width*.94)
            bounds = [body_top-.3]
            for y in edges:
                if y - bounds[-1] > 1.5:
                    bounds.append(y)
            if len(bounds) < 2:
                raise ValueError("no recognizable horizontal row separators")
            cell_rows = []
            for lo, hi in zip(bounds, bounds[1:]):
                cols = [[] for _ in HEADERS]
                for w in body:
                    cy = (w["top"] + w["bottom"])/2
                    if lo <= cy < hi:
                        j = bisect_right([x-3 for x in anchors], w["x0"])-1
                        if j < 0:
                            raise ValueError("text outside columns")
                        cols[j].append(w)
                cell_rows.append([line_text(c) for c in cols])
            if any((w["top"]+w["bottom"])/2 >= bounds[-1] for w in body):
                raise ValueError("unparsed text below final table rule")
            pages.append(cell_rows)
    if len(set(headers)) != 1:
        raise ValueError("report timestamps disagree across pages")
    return headers[0], pages


def schedule_index(rows):
    result = defaultdict(set)
    for row in rows:
        d = date.fromisoformat(row["game_date"]).isoformat()
        g = matchup(row["matchup"])
        t = stamp(row["tip_utc"])
        if t.astimezone(ET).date().isoformat() != d:
            raise ValueError("schedule tip disagrees with Eastern slate date")
        result[d, g].add(t)
    return result


def schedule_join(row, schedule, report_utc):
    tips = schedule.get((row["game_date"], row["matchup"]), set())
    if len(tips) != 1:
        return {"tip_utc": None, "schedule_state": "MISSING_OR_AMBIGUOUS",
                "pregame": None, "minutes_to_tip": None}
    tip = next(iter(tips))
    local_clock = tip.astimezone(ET).strftime("%I:%M")
    if local_clock != row["clock_et_raw"]:
        return {"tip_utc": None, "schedule_state": "CLOCK_CONFLICT",
                "pregame": None, "minutes_to_tip": None}
    return {"tip_utc": tip.isoformat(), "schedule_state": "MATCHED",
            "pregame": report_utc < tip, "minutes_to_tip": (tip-report_utc).total_seconds()/60}


def roster_identity(row, rosters, report_utc):
    """Optional as-of team roster snapshots, never target-game box rosters."""
    team_rows = [(stamp(r["observed_at_utc"]), r) for r in rosters
                 if TEAM_ALIASES.get(clean(r["team"])) == row["team"]]
    eligible = [(t,r) for t,r in team_rows if timedelta(0) <= report_utc-t <= timedelta(days=7)]
    if not eligible:
        return {"player_id": None, "identity_state": "NO_TIMELY_ROSTER"}
    latest = max(t for t,_ in eligible)
    matches = {clean(r["player_id"]) for t,r in eligible if t == latest and
               normalize_name(r["player"]) == normalize_name(row["player"]) and clean(r["player_id"])}
    return {"player_id": next(iter(matches)) if len(matches)==1 else None,
            "identity_state": "PRIOR_ROSTER_NAME" if len(matches)==1 else "UNKNOWN_OR_AMBIGUOUS",
            "roster_observed_at_utc": latest.isoformat()}


def ingest(blob, url, schedule_rows, rosters=(), retrieved_at=None):
    header, pages = extract_pdf(blob)
    published = report_time(header, url)
    retrieved = stamp(retrieved_at) if retrieved_at else None
    if retrieved is not None and retrieved < published:
        raise ValueError("retrieval precedes report time")
    records, groups = parse_cells(pages)
    schedule = schedule_index(schedule_rows)
    for row in groups + records:
        row.update(schedule_join(row, schedule, published))
    for row in records:
        row.update(roster_identity(row, rosters, published))
    return {"policy": "OFFLINE_RESEARCH_ONLY", "parser_version": VERSION,
            "source_url": url, "report_header": header, "report_timezone": "America/New_York",
            "report_utc": published.isoformat(), "retrieved_at_utc": retrieved.isoformat() if retrieved else None,
            "sha256": hashlib.sha256(blob).hexdigest(), "pages": len(pages),
            "team_reports": groups, "listed_players": records,
            "limitations": ["Historical replay; not evidence of live capture.",
                            "Schedule and roster inputs must be independently verified.",
                            "Missing team/player reports do not imply availability.",
                            "Only current layout supported; no automatic probability or V1 changes."]}


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pdf", required=True, type=Path)
    p.add_argument("--url", required=True)
    p.add_argument("--schedule", required=True, type=Path)
    p.add_argument("--roster", type=Path)
    p.add_argument("--retrieved-at", help="actual recorded retrieval time, not parse time")
    a = p.parse_args()
    blob = a.pdf.read_bytes()
    if len(blob) > 20_000_000 or not blob.startswith(b"%PDF-"):
        p.error("expected local PDF no larger than 20 MB")
    print(json.dumps(ingest(blob, a.url, read_csv(a.schedule),
                            read_csv(a.roster) if a.roster else [], a.retrieved_at),
                     indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
