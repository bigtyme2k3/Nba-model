"""Offline report coverage, identity and participation audit; no forecast authority."""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import math
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from research.official_injury_report_shadow import ET, ReportError, _key, parse_pdf
from research.official_injury_identity_shadow import (
    ESPN_ABBR, HistoryIndex, IdentityError, RAW_BOX_FIELDS, _canonical, _day,
    _id, _instant, _name, _season_start, _v, load_history,
)
from teams import TEAM_ABBR

SCORE_FIELDS = {"game_id", "game_date", "home_team", "away_team", "status", "is_final"}
BOX_FIELDS = RAW_BOX_FIELDS | {"game_id", "home_away", "minutes"}
FEED_FIELDS = {"game_date", "team", "player", "player_id", "scraped_at"}


def matchup(away, home):
    a, h = _canonical(away), _canonical(home)
    if a == h:
        raise IdentityError("Self-matchup")
    return f"{TEAM_ABBR[a]}@{TEAM_ABBR[h]}"


def scheduled_tips(ledger, day, published):
    """Only archive observations known before report, themselves before scheduled tip.

    This measures publication versus archived scheduled tip, not actual tipoff.
    Conflicting eligible tips are never resolved using later knowledge.
    """
    tips = defaultdict(set)
    for r in ledger:
        if r.get("date") != day:
            continue
        try:
            tip = _instant(r["tip"])
            recorded = _instant(r["recorded_at_utc"])
            generated = _instant(r["prediction_generated_at"])
            game = matchup(r["away"], r["home"])
        except (IdentityError, KeyError, TypeError, AttributeError):
            continue
        if (tip.astimezone(ET).date().isoformat() == day
                and generated <= recorded <= published and recorded < tip):
            tips[game].add(tip)
    return tips


def final_games(scores, day):
    by_game, ids = {}, set()
    for r in scores:
        if _v(r, "game_date") != day:
            raise IdentityError("Score CSV must contain exactly the requested slate")
        game = matchup(_v(r, "away_team"), _v(r, "home_team"))
        event = _v(r, "game_id")
        if not event or event in ids or game in by_game:
            raise IdentityError("Duplicate or missing score game identity")
        ids.add(event)
        by_game[game] = (event, _v(r, "status") == "STATUS_FINAL"
                         and _v(r, "is_final").casefold() == "true")
    return by_game


def box_index(boxes, day, games):
    by_event = defaultdict(list)
    expected = {event: game for game, (event, final) in games.items() if final}
    invalid = set()
    for r in boxes:
        if _v(r, "game_date") != day:
            raise IdentityError("Result box CSV must contain exactly the requested slate")
        event = _v(r, "game_id")
        if event not in expected:
            raise IdentityError("Box event missing from final score file")
        try:
            if _v(r, "source") != "espn_api":
                raise IdentityError("Unrecognized box source")
            t = _canonical(f"{_v(r, 'team_location')} {_v(r, 'team_name')}")
            abbr = _v(r, "team_abbr")
            if ESPN_ABBR.get(abbr, abbr) != TEAM_ABBR[t]:
                raise IdentityError("Box team code differs")
            away, home = expected[event].split("@")
            side = _v(r, "home_away")
            if side not in ("away", "home") or TEAM_ABBR[t] != (away if side == "away" else home):
                raise IdentityError("Box side differs from final score")
            by_event[event].append((t, _key(_name(_v(r, "player_name"))),
                                    _id(_v(r, "player_id")), r))
        except IdentityError:
            invalid.add(event)
    # A malformed game is excluded wholesale; no fallback to its remaining rows.
    for event, rs in by_event.items():
        if len({r[0] for r in rs}) != 2 or len({r[2] for r in rs}) != len(rs):
            invalid.add(event)
    return by_event, invalid


def participation(row):
    flag = _v(row, "did_not_play").casefold()
    raw = _v(row, "minutes")
    try:
        mins = float(raw) if raw else None
    except ValueError:
        return "UNKNOWN", None
    if mins is not None and (not math.isfinite(mins) or mins < 0):
        return "UNKNOWN", None
    if flag == "false" and mins is not None and mins > 0:
        return "PLAYED", mins
    if flag == "true" and (mins is None or mins == 0):
        return "DNP_EXPLICIT", mins
    return "UNKNOWN", None


def match_box(rows, team, name, history):
    """Retrospective exact name/team + same-source ID check, not a pre-tip roster."""
    key = _key(name)
    matched = [r for r in rows if r[0] == team and r[1] == key]
    pid = history["history_name_espn_id"]
    if history["history_status"] in {"AMBIGUOUS_NAME_IDS", "AMBIGUOUS_LATEST_BOX_IDENTITY"}:
        return "HISTORY_AMBIGUOUS", None, "UNKNOWN", None
    if not matched:
        conflict = any(r[1] == key or (pid and r[2] == pid) for r in rows)
        return ("OTHER_TEAM_OR_NAME_CONFLICT" if conflict else "NOT_LISTED_IN_BOX",
                None, "UNKNOWN", None)
    if len(matched) != 1 or (pid and matched[0][2] != pid):
        return "BOX_IDENTITY_CONFLICT", None, "UNKNOWN", None
    if any(r[1] == key and r[2] != matched[0][2] for r in rows):
        return "BOX_IDENTITY_CONFLICT", None, "UNKNOWN", None
    outcome, mins = participation(matched[0][3])
    evidence = "PRIOR_ID_CORROBORATED_IN_BOX" if pid else "POSTGAME_NAME_TEAM_CANDIDATE"
    return evidence, matched[0][2], outcome, mins


def feed_quality(rows, day, expected_teams):
    """Transport success is not identity completeness or verified submission coverage."""
    counts, teams = Counter(), Counter()
    for r in rows:
        if _v(r, "game_date") != day:
            raise IdentityError("Feed CSV must contain exactly the requested slate")
        counts["rows"] += 1
        try:
            t = _canonical(_v(r, "team"))
        except IdentityError:
            t = None
            counts["missing_or_unknown_team"] += 1
        try:
            _id(_v(r, "player_id"))
            valid_id = True
        except IdentityError:
            valid_id = False
            counts["missing_or_invalid_id"] += 1
        if t:
            teams[t] += 1
        if t and valid_id and _key(_v(r, "player")):
            counts["team_id_name_present"] += 1
        else:
            counts["identity_fields_incomplete"] += 1
    n = counts["rows"]
    return {**{key: counts[key] for key in ("rows", "missing_or_unknown_team",
                 "missing_or_invalid_id", "team_id_name_present", "identity_fields_incomplete")},
            "identity_field_status": ("EMPTY_UNKNOWN" if not n else
                                      "INCOMPLETE" if counts["identity_fields_incomplete"] else
                                      "PRESENT_NOT_VERIFIED"),
            "scheduled_teams_with_any_team_scoped_rows": len(set(teams) & expected_teams),
            "scheduled_teams": len(expected_teams),
            "submission_coverage_verified": False,
            "model_override": False}


def audit(report, day, history_rows, scores, boxes, ledger, feed=None):
    target = _day(day)
    published = _instant(report["published_at_et"]).astimezone(ET)
    sections = [s for s in report["sections"] if s["game_date"] == day]
    if not sections:
        raise IdentityError("Report has no sections for requested slate")
    cutoff = min(target, published.date())
    history = HistoryIndex(load_history(history_rows, _season_start(cutoff), cutoff), cutoff)
    games = final_games(scores, day)
    box, invalid = box_index(boxes, day, games)
    tips = scheduled_tips(ledger, day, published)
    report_games = {s["matchup"] for s in sections}
    rows, timing = [], {}
    for game in report_games | games.keys():
        candidates = tips[game]
        tip = next(iter(candidates)) if len(candidates) == 1 else None
        timing[game] = {
            "scheduled_tip": tip.isoformat() if tip else None,
            "publication_timing": ("CONFLICTING_ARCHIVED_TIPS" if len(candidates) > 1 else
                                   "NO_PRIOR_ARCHIVED_TIP" if not tip else
                                   "BEFORE_SCHEDULED_TIP" if published < tip else
                                   "AT_OR_AFTER_SCHEDULED_TIP"),
            "publication_minutes_before_scheduled_tip": (round((tip-published).total_seconds()/60, 2)
                                                          if tip else None),
        }
    for s in sections:
        game, team = s["matchup"], s["team"]
        if TEAM_ABBR[team] not in game.split("@"):
            raise IdentityError("Report team differs from matchup")
        event, final = games.get(game, (None, False))
        for p in s["players"]:
            hist = history.candidate(p["name"], team)
            if not final or event in invalid or not box[event]:
                match, pid, outcome, mins = "NO_VALID_FINAL_BOX", None, "UNKNOWN", None
            else:
                match, pid, outcome, mins = match_box(box[event], team, p["name"], hist)
            before = timing[game]["publication_timing"] == "BEFORE_SCHEDULED_TIP"
            # OUT/played is a discrepancy to investigate, not medical or source truth.
            review = ("OUT_PLAYED_REVIEW" if before and outcome == "PLAYED" and p["status"] == "OUT"
                      else None)
            rows.append({"game_date": day, "matchup": game, "team": team,
                         "name": p["name"], "report_status": p["status"],
                         "prior_box_status": hist["history_status"],
                         "prior_espn_id_candidate": hist["candidate_espn_id"],
                         "postgame_identity_evidence": match, "postgame_espn_id": pid,
                         "actual_participation": outcome, "actual_minutes": mins,
                         "publication_timing": timing[game]["publication_timing"],
                         "discrepancy_review": review, "pre_tip_roster_verified": False,
                         "model_override": False})
    before_rows = [r for r in rows if r["publication_timing"] == "BEFORE_SCHEDULED_TIP"]
    expected_teams = {t for t, abbr in TEAM_ABBR.items()
                      if any(abbr in g.split("@") for g in games)}
    return {"schema": "official_injury_participation_shadow_v1", "mode": "OFFLINE_RESEARCH_ONLY",
            "slate_date": day, "report_published_at_et": published.isoformat(),
            "report_sha256": report.get("input_sha256"), "model_override": False,
            "score_file_games": len(games), "report_games": len(report_games),
            "matching_games": len(report_games & games.keys()),
            "score_games_missing_report": sorted(games.keys() - report_games),
            "report_games_missing_scores": sorted(report_games - games.keys()),
            "team_submission_counts": dict(Counter(s["submission"] for s in sections)),
            "publication_timing_counts": dict(Counter(v["publication_timing"] for v in timing.values())),
            "game_timing": timing,
            "invalid_box_games": len(invalid), "player_rows": len(rows),
            "identity_evidence_counts": dict(Counter(r["postgame_identity_evidence"] for r in rows)),
            "participation_counts": dict(Counter(r["actual_participation"] for r in rows)),
            "before_scheduled_tip_rows": len(before_rows),
            "before_scheduled_tip_participation": dict(Counter(r["actual_participation"] for r in before_rows)),
            "before_scheduled_tip_status_outcome": {
                status: dict(Counter(r["actual_participation"] for r in before_rows if r["report_status"] == status))
                for status in sorted({r["report_status"] for r in before_rows})},
            "out_played_review_count": sum(r["discrepancy_review"] == "OUT_PLAYED_REVIEW" for r in rows),
            "verified_pretip_roster_memberships": 0,
            "feed_identity_quality": feed_quality(feed, day, expected_teams) if feed is not None else None,
            "rows": rows}


def read_csv(path, fields):
    raw = path.read_bytes()
    data = gzip.decompress(raw) if path.suffix == ".gz" else raw
    reader = csv.DictReader(io.StringIO(data.decode("utf-8")))
    if not reader.fieldnames or not fields <= set(reader.fieldnames):
        raise IdentityError(f"Missing required columns: {path.name}")
    return list(reader), hashlib.sha256(raw).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--slate-date", required=True)
    for arg in ("history", "scores", "boxes", "game-ledger"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--injury-feed", type=Path)
    args = parser.parse_args()
    try:
        report = parse_pdf(args.pdf)
        history, hh = read_csv(args.history, RAW_BOX_FIELDS)
        scores, sh = read_csv(args.scores, SCORE_FIELDS)
        boxes, bh = read_csv(args.boxes, BOX_FIELDS)
        raw_ledger = args.game_ledger.read_bytes()
        ledger = [json.loads(line) for line in raw_ledger.splitlines() if line.strip()]
        feed, fh = read_csv(args.injury_feed, FEED_FIELDS) if args.injury_feed else (None, None)
        result = audit(report, args.slate_date, history, scores, boxes, ledger, feed)
        result["input_hashes"] = {"history": hh, "scores": sh, "boxes": bh,
                                  "game_ledger": hashlib.sha256(raw_ledger).hexdigest(), "injury_feed": fh}
    except (ReportError, OSError, csv.Error, ValueError, TypeError) as exc:
        parser.exit(2, f"Participation audit rejected: {exc}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
