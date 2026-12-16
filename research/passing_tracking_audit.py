"""Offline single-slate NBA passing tracking validation. Never fetches or publishes.

The tracking input is a manually normalized dated Totals table, not season averages.
The box input is an existing final ESPN result_player_box_YYYY-MM-DD.csv.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import unicodedata
from collections import Counter, defaultdict
from datetime import date

from research.passing_source_authorization import require_authorized_tracking


def _key(name, team):
    normalized = unicodedata.normalize("NFKD", name.strip().casefold())
    name = "".join(c for c in normalized if c.isalnum())
    # Explicit source alias verified on Dec 12 and Dec 14; never strip suffixes globally.
    name = {"bobbyportisjr": "bobbyportis"}.get(name, name)
    team = team.strip().upper()
    team = {"SA": "SAS", "GS": "GSW", "NY": "NYK", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX"}.get(team, team)
    if not name or not team:
        raise ValueError("missing identity")
    return name, team


def _number(value, integer=False):
    n = float(value)
    if not math.isfinite(n) or n < 0 or (integer and not n.is_integer()):
        raise ValueError("invalid nonnegative count")
    return int(n) if integer else n


def audit(tracking, boxes, slate):
    if date.fromisoformat(slate).isoformat() != slate:
        raise ValueError("slate must be YYYY-MM-DD")
    errors, exclusions, paired = [], [], []
    index = defaultdict(list)
    box_ids = set()
    for i, b in enumerate(boxes, 1):
        try:
            if b["game_date"] != slate:
                raise ValueError("wrong box date")
            if b["did_not_play"].lower() == "true":
                continue
            if b["did_not_play"].lower() != "false":
                raise ValueError("invalid DNP flag")
            key = _key(b["player_name"], b["team_abbr"])
            pid, gid = b["player_id"].strip(), b["game_id"].strip()
            if not pid or not gid or (gid, pid) in box_ids:
                raise ValueError("missing or duplicate game/player identifier")
            box_ids.add((gid, pid))
            index[key].append((gid, pid, _number(b["minutes"]), _number(b["ast"], True)))
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
            errors.append({"box_row": i, "reason": str(exc)})
    seen = Counter()
    for i, t in enumerate(tracking, 1):
        try:
            if t["game_date"] != slate or _number(t["gp"], True) != 1:
                raise ValueError("not a single-game row for slate")
            key = _key(t["player_name"], t["team_abbr"])
            seen[key] += 1
            if seen[key] != 1 or len(index[key]) != 1:
                raise ValueError("duplicate, unmatched or ambiguous identity")
            gid, pid, box_min, box_ast = index[key][0]
            minutes = _number(t["minutes"])
            ast = _number(t["ast"], True)
            potential = _number(t["potential_ast"], True)
            passes = _number(t["passes_made"], True)
            received = _number(t["passes_received"], True)
            if minutes != box_min or ast != box_ast:
                raise ValueError("box minutes or actual assists disagree")
            reason = None
            if ast > potential:
                reason = "ASSISTS_EXCEED_POTENTIAL"
            elif potential == 0:
                reason = "ZERO_POTENTIAL"
            if reason:
                exclusions.append({"game_id": gid, "player_id": pid, "reason": reason})
            paired.append({"game_date": slate, "game_id": gid, "player_id": pid,
                           "player_name": t["player_name"], "minutes": minutes,
                           "ast": ast, "potential_ast": potential, "passes_made": passes,
                           "passes_received": received, "conversion": None if reason else ast / potential,
                           "conversion_exclusion": reason})
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
            errors.append({"tracking_row": i, "reason": str(exc)})
    missing = sorted(set(box_ids) - {(r["game_id"], r["player_id"]) for r in paired})
    if missing:
        errors.append({"reason": "box appearances without verified tracking", "count": len(missing)})
    if not tracking or not box_ids:
        errors.append({"reason": "empty slate or tracking sample"})
    return {"slate": slate, "status": "BLOCKED" if errors else "VALIDATED_WITH_EXCLUSIONS" if exclusions else "VALIDATED",
            "tracking_rows": len(tracking), "box_appearances": len(box_ids),
            "matched_rows": len(paired), "games": len({g for g, _ in box_ids}),
            "conversion_rows": 0 if errors else sum(r["conversion"] is not None for r in paired),
            "conversion_exclusions": exclusions, "errors": errors,
            "rows": [] if errors else paired, "research_only": True}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--date", required=True)
    p.add_argument("--tracking", required=True)
    p.add_argument("--source-manifest", required=True, help="Verified source rights, owner approval, and exact input hash")
    p.add_argument("--box", required=True)
    args = p.parse_args()
    try:
        require_authorized_tracking(args.source_manifest, args.tracking)
    except ValueError as exc:
        p.error(str(exc))
    with open(args.tracking, newline="", encoding="utf-8-sig") as f:
        tracking = list(csv.DictReader(f))
    with open(args.box, newline="", encoding="utf-8-sig") as f:
        boxes = list(csv.DictReader(f))
    result = audit(tracking, boxes, args.date)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 1 if result["status"] == "BLOCKED" else 0


if __name__ == "__main__":
    raise SystemExit(main())
