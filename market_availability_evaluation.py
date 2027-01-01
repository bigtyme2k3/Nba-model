"""Retrospective labels for shadow market availability, never a pre-tip feature.

Explicit DNP is a participation proxy, not proof of injury or a late change.
No missing box-score player or unverified injury team is labeled negative.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from market_availability_monitor import (POLICY, canonical_team, grouped, name_token,
                                         number, stamp)

UNKNOWN = "UNKNOWN"
ASSESSABLE = {"OBSERVED_CLOSE", "NOT_OBSERVED_REVIEW"}


def final_score(rows, game, slate):
    if len(rows) != 1:
        return False
    r = rows[0]
    return (r.get("game_date") == slate and r.get("status") == "STATUS_FINAL"
            and r.get("is_final") == "True" and r.get("in_progress") == "False"
            and canonical_team(r.get("home_team")) == game.get("home_team")
            and canonical_team(r.get("away_team")) == game.get("away_team"))


def participation(rows, game, slate):
    if len(rows) != 1:
        return {"participation": UNKNOWN, "reason": "MISSING_OR_AMBIGUOUS_BOX_ROW"}
    r = rows[0]
    team = canonical_team(f'{r.get("team_location", "")} {r.get("team_name", "")}')
    if (r.get("game_date") != slate or r.get("source") != "espn_api"
            or not r.get("player_id") or not team or r.get("home_away") not in {"home", "away"}
            or game.get(r["home_away"] + "_team") != team):
        return {"participation": UNKNOWN, "reason": "INVALID_BOX_IDENTITY"}
    try:
        minutes = number(r["minutes"]) if r.get("minutes") not in (None, "") else None
        dnp = r.get("did_not_play")
        if dnp == "False" and minutes is not None and 0 < minutes <= 88:
            label = "PLAYED"
        elif dnp in {"True", "False"} and minutes in (None, 0):
            # A DNP/zero-minute record must not conflict with positive box counts.
            fields = ("pts", "reb", "ast", "stl", "blk", "tov", "fg_made", "fg_att",
                      "threes_made", "threes_att", "ft_made", "ft_att", "oreb", "dreb")
            if any(r.get(f) not in (None, "") and number(r[f]) != 0 for f in fields):
                raise ValueError("conflicting nonzero box count")
            label = "EXPLICIT_DNP" if dnp == "True" else "ZERO_MINUTES" if minutes == 0 else UNKNOWN
        else:
            label = UNKNOWN
        return {"participation": label, "player_id": r["player_id"], "team": team,
                "box_player": r.get("player_name"), "actual_minutes": minutes}
    except (KeyError, TypeError, ValueError, OverflowError):
        return {"participation": UNKNOWN, "reason": "INVALID_BOX_VALUES"}


def injury_context(audits, game, slate, player, team):
    """Independent final audit; blank/unverified is unknown, not healthy."""
    unknown = {"injury_report": UNKNOWN}
    if not team or len(audits) != 1:
        return unknown
    a = audits[0]
    try:
        checked = stamp(a["checked_at_utc"])
        cutoff = stamp(game["safe_cutoff"])
        if (stamp(a["tip"]) != stamp(game["scheduled_tip"]) or not 0 < (cutoff-checked).total_seconds()/60 <= 20
                or a.get("source_errors") or a.get("status") not in {"REVIEW_REQUIRED", "NO_FLAGS_REPORTED"}):
            return unknown
        sides = a["teams"]
        if any(canonical_team(sides[side]["name"]) != game[side+"_team"] for side in ("home", "away")):
            return unknown
        t = next(x for x in sides.values() if canonical_team(x.get("name")) == team)
        if t.get("injury_status") != "REPORTED":
            return unknown
        observations = [x for x in t.get("injuries", []) if name_token(str(x.get("name") or "")) == name_token(player)]
        if len(observations) > 1:
            return unknown
        status = observations[0].get("status") if observations else "NOT_LISTED"
        if status not in {"OUT", "AVAILABLE", "QUESTIONABLE", "DOUBTFUL", "PROBABLE", "NOT_LISTED"}:
            return unknown
        return {"injury_report": status, "injury_checked_at": checked.isoformat(),
                "injury_audit_after_market_capture": checked > stamp(game["later_at"])}
    except (KeyError, TypeError, ValueError, StopIteration, AttributeError):
        return unknown


def metrics(rows, field, positive, negative):
    """Binary descriptive rates on explicitly labeled assessable observations only."""
    c = Counter()
    for r in rows:
        observed = r.get("market_observation")
        label = r.get(field)
        if observed not in ASSESSABLE:
            c["insufficient_market_coverage"] += 1
            continue
        if label not in positive | negative:
            c["unknown_or_nonbinary_label"] += 1
            continue
        alert = observed == "NOT_OBSERVED_REVIEW"
        actual = label in positive
        c["tp" if alert and actual else "fp" if alert else "fn" if actual else "tn"] += 1
    tp, fp, fn, tn = (c[k] for k in ("tp", "fp", "fn", "tn"))
    return {**{k: c[k] for k in ("tp", "fp", "fn", "tn", "insufficient_market_coverage", "unknown_or_nonbinary_label")},
            "precision": tp/(tp+fp) if tp+fp else None,
            "recall": tp/(tp+fn) if tp+fn else None,
            "false_positive_rate": fp/(fp+tn) if fp+tn else None,
            "labeled_assessable": tp+fp+fn+tn}


def evaluate(reports, scores, boxes, audit=None):
    """Compare frozen monitor outputs to actual source labels after the slate."""
    if not reports or any(r.get("policy") != POLICY or not r.get("research_only")
                          or r.get("model_override") is not False or r.get("eligibility_authority") is not False
                          for r in reports):
        raise ValueError("expected advisory monitor reports")
    dates = {r.get("date") for r in reports}
    if len(dates) != 1 or None in dates:
        raise ValueError("one slate per evaluation")
    slate = next(iter(dates))
    scores_by = grouped(scores, lambda r: r.get("game_id"))
    boxes_by = grouped(boxes, lambda r: (r.get("game_id"), name_token(str(r.get("player_name") or ""))))
    box_ids = Counter((r.get("game_id"), r.get("player_id")) for r in boxes if r.get("player_id"))
    audits_by = grouped(audit.get("games", []), lambda r: r.get("event_id")) if audit and audit.get("date") == slate and not audit.get("errors") else {}
    # A game can be present in several captures; do not count it several times.
    games = grouped([g for r in reports for g in r.get("games", []) if g.get("status") == "COMPARED"],
                    lambda g: g.get("schedule_event_id"))
    observations, skipped = [], []
    for game_id, gg in games.items():
        if not game_id or len(gg) != 1:
            skipped.append({"game_id": game_id, "reason": "AMBIGUOUS_GAME_REPORT"})
            continue
        g = gg[0]
        if not final_score(scores_by.get(game_id, []), g, slate):
            skipped.append({"game_id": game_id, "reason": "NO_MATCHING_FINAL_SCORE"})
            continue
        if not isinstance(g.get("player_observations"), list) or not g["player_observations"]:
            skipped.append({"game_id": game_id, "reason": "NO_MARKET_PLAYER_POPULATION"})
            continue
        by_name = grouped(g["player_observations"], lambda r: name_token(str(r.get("player") or "")))
        material = {name_token(s["player"]) for s in g.get("signals", [])
                    if s.get("type") == "CROSS_BOOK_LINE_MOVE" and s.get("material")}
        for token, oo in by_name.items():
            if not token or len(oo) != 1:
                skipped.append({"game_id": game_id, "reason": "AMBIGUOUS_MARKET_PLAYER", "rows": len(oo)})
                continue
            o = oo[0]
            label = participation(boxes_by.get((game_id, token), []), g, slate)
            if label.get("player_id") and box_ids[game_id, label["player_id"]] != 1:
                label = {"participation": UNKNOWN, "reason": "AMBIGUOUS_BOX_PLAYER_ID"}
            injury = injury_context(audits_by.get(game_id, []), g, slate, o["player"], label.get("team"))
            observations.append({"game_id": game_id, "game": g["game"], "player": o["player"],
                                 "market_observation": o["status"], "material_move": token in material,
                                 **label, **injury})
    return {"date": slate, "policy": "RETROSPECTIVE_PARTICIPATION_PROXY_ONLY", "research_only": True,
            "no_model_authority": True, "games_evaluated": len({r["game_id"] for r in observations}),
            "players": len(observations), "participation_counts": dict(Counter(r["participation"] for r in observations)),
            "injury_report_counts": dict(Counter(r["injury_report"] for r in observations)),
            "material_move_participation": dict(Counter(r["participation"] for r in observations if r["material_move"])),
            "explicit_dnp_proxy": metrics(observations, "participation", {"EXPLICIT_DNP"}, {"PLAYED"}),
            # NOT_LISTED, probable/questionable/doubtful aren't confirmed non-OUT labels.
            "explicit_injury_report_proxy": metrics(observations, "injury_report", {"OUT"}, {"AVAILABLE"}),
            "skipped": skipped, "observations": observations}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reports", type=Path, nargs="+", required=True)
    p.add_argument("--scores", type=Path, required=True)
    p.add_argument("--player-box", type=Path, required=True)
    p.add_argument("--final-audit", type=Path)
    a = p.parse_args()
    def read(path):
        with path.open(newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    report = evaluate([json.loads(x.read_text()) for x in a.reports], read(a.scores), read(a.player_box),
                      json.loads(a.final_audit.read_text()) if a.final_audit else None)
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
