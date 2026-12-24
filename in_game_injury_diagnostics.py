"""Postgame-only injury/rotation diagnostics. No grading or model mutation."""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from prediction_diagnostics import normalize_name, number

CAUSES = {"IN_GAME_INJURY_EXIT", "FOUL_TROUBLE", "EJECTION", "ROTATION_CHANGE",
          "MINUTES_RESTRICTION"}
SETTLED = {"WIN", "LOSS", "PUSH", "VOID"}


def timestamp(value):
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("timezone required")
    return dt.astimezone(timezone.utc)


def truth(value):
    return str(value).strip().lower() in {"true", "1", "yes"}


def valid_number(value):
    x = number(value)
    return x if x is not None and x >= 0 else None


def stats(rows):
    # Same matched sample for current and shadow; separately count missing shadow.
    paired = [r for r in rows if r["shadow_minutes"] is not None]
    def mae(items, field):
        return round(sum(abs(r[field] - r["actual_minutes"]) for r in items) / len(items), 4) if items else None
    return {"players": len(rows), "minutes_mae": mae(rows, "projected_minutes"),
            "paired_players": len(paired), "paired_current_mae": mae(paired, "projected_minutes"),
            "paired_shadow_mae": mae(paired, "shadow_minutes")}


def summarize_settlements(rows):
    """Report recorded outcomes and flat-unit hypothetical P/L, not transactions."""
    outcomes = Counter(str(r.get("outcome") or "UNKNOWN").upper() for r in rows)
    priced, profit = 0, 0.0
    for r in rows:
        outcome = str(r.get("outcome") or "").upper()
        odds = number(r.get("odds"))
        if outcome not in {"WIN", "LOSS", "PUSH"} or odds is None or abs(odds) < 100:
            continue
        priced += 1
        profit += (odds / 100 if odds > 0 else 100 / abs(odds)) if outcome == "WIN" else -1 if outcome == "LOSS" else 0
    return {"records": len(rows), "outcomes": dict(outcomes), "priced_settled": priced,
            "net_units_flat": round(profit, 6) if priced else None,
            "roi_flat": round(profit / priced, 6) if priced else None}


def analyze(prediction, scores, boxes, annotations, execution_rows=(), now=None):
    now = now or datetime.now(timezone.utc)
    day = prediction.get("date")
    out = {"date": day, "policy": "POSTGAME_DIAGNOSTICS_ONLY_NO_LEDGER_MUTATION",
           "forecast_generated_at": prediction.get("generated"), "status": "UNVERIFIED",
           "players": [], "unmatched": {}, "annotation_rejections": [],
           "settlements": {}, "cohorts": {}}
    try:
        generated = timestamp(prediction["generated"])
        if generated > now or not day:
            return out
    except (KeyError, ValueError, TypeError):
        return out
    finals, box_index, annotations_index = defaultdict(list), defaultdict(list), defaultdict(list)
    for r in scores:
        if r.get("game_date") == day and truth(r.get("is_final")) and r.get("game_id"):
            finals[(r.get("home_team"), r.get("away_team"))].append(r)
    for r in boxes:
        if r.get("game_date") == day and r.get("game_id") and r.get("home_away") in {"home", "away"}:
            box_index[(str(r["game_id"]), r["home_away"], normalize_name(r.get("player_name")))].append(r)
    for a in annotations:
        try:
            key = (str(a["game_id"]), str(a["player_id"]))
            observed = timestamp(a["observed_at_utc"])
            if (a.get("date") != day or not all(key) or a.get("cause") not in CAUSES
                    or not str(a.get("source_url") or "").startswith("https://")
                    or a.get("verification") != "MANUALLY_VERIFIED"
                    or not generated < observed <= now):
                raise ValueError("invalid annotation")
            annotations_index[key].append(a)
        except (KeyError, TypeError, ValueError):
            out["annotation_rejections"].append("INVALID_OR_UNDATED_ANNOTATION")

    misses = Counter()
    seen_games = Counter(((g.get("home") or {}).get("name"), (g.get("away") or {}).get("name")) for g in prediction.get("games", []))
    matched = {}
    for g in prediction.get("games", []):
        home, away = (g.get("home") or {}).get("name"), (g.get("away") or {}).get("name")
        candidates = finals.get((home, away), [])
        try:
            tip = timestamp(g["tip"])
            if not generated < tip < now:
                raise ValueError("not pregame forecast")
        except (KeyError, TypeError, ValueError):
            misses["INVALID_FORECAST_TIME"] += 1
            continue
        if not home or not away or seen_games[(home, away)] != 1 or len(candidates) != 1:
            misses["NO_UNIQUE_FINAL"] += 1
            continue
        game_id = str(candidates[0]["game_id"])
        name_counts = Counter(normalize_name(p.get("player")) for p in g.get("props", []))
        for p in g.get("props", []):
            name = normalize_name(p.get("player"))
            team = p.get("team")
            side = "home" if team == home else "away" if team == away else None
            rows = box_index.get((game_id, side, name), [])
            if not name or name_counts[name] != 1 or not side or len(rows) != 1:
                misses["NO_UNIQUE_PLAYER_BOX"] += 1
                continue
            box = rows[0]
            player_id = str(box.get("player_id") or "")
            actual, projected = valid_number(box.get("minutes")), valid_number(p.get("proj_min"))
            shadow = valid_number(p.get("shadow_stabilized_minutes"))
            if not player_id or truth(box.get("did_not_play")) or actual is None or actual <= 0 or projected is None:
                misses["DNP_OR_MISSING_MINUTES"] += 1
                continue
            label = "UNANNOTATED"
            source = None
            notes = annotations_index.get((game_id, player_id), [])
            if len(notes) == 1:
                a = notes[0]
                if normalize_name(a.get("player")) == name and a.get("team") == team and timestamp(a["observed_at_utc"]) >= tip:
                    label, source = a["cause"], a["source_url"]
                else:
                    misses["ANNOTATION_IDENTITY_OR_TIME_MISMATCH"] += 1
            elif len(notes) > 1:
                misses["AMBIGUOUS_ANNOTATION"] += 1
            row = {"game_id": game_id, "game": f"{away} @ {home}", "player": p["player"],
                   "player_id": player_id, "team": team, "projected_minutes": projected,
                   "actual_minutes": actual, "shadow_minutes": shadow,
                   "minutes_error": round(actual - projected, 4), "cause": label,
                   "source_url": source, "large_shortfall": projected - actual >= 5}
            out["players"].append(row)
            matched[(row["game"], name)] = row
    out["unmatched"] = dict(misses)
    rows = out["players"]
    injured = [r for r in rows if r["cause"] == "IN_GAME_INJURY_EXIT"]
    other = [r for r in rows if r["cause"] != "IN_GAME_INJURY_EXIT"]
    out["cohorts"] = {"all": stats(rows), "documented_injury_exits": stats(injured),
                      "excluding_documented_injury_exits": stats(other),
                      "unannotated": stats([r for r in rows if r["cause"] == "UNANNOTATED"])}
    out["cause_counts"] = dict(Counter(r["cause"] for r in rows))
    # Same forecast and exact execution snapshot only; no mixing morning or later prices.
    eligible = []
    rejected = Counter()
    ids = Counter(str(r.get("execution_snapshot_id") or "") for r in execution_rows)
    for r in execution_rows:
        if r.get("date") != day or r.get("market") != "PROP" or r.get("decision") not in {"BET", "STRONG"}:
            continue
        try:
            if timestamp(r["prediction_generated_at_utc"]) != generated:
                continue
        except (KeyError, ValueError, TypeError):
            continue
        key = str(r.get("execution_snapshot_id") or "")
        if not key or ids[key] != 1:
            rejected["MISSING_OR_DUPLICATE_SNAPSHOT_ID"] += 1
            continue
        eligible.append(r)
    # Keep all card outcomes including unmatched players and injury exits.
    injury_rows = [r for r in eligible if matched.get((r.get("game"), normalize_name(r.get("player"))), {}).get("cause") == "IN_GAME_INJURY_EXIT"]
    out["settlements"] = {"full_execution_card": summarize_settlements(eligible),
                          "documented_injury_exit_subset": summarize_settlements(injury_rows),
                          "rejected": dict(rejected),
                          "scope": "Same-forecast PROP BET/STRONG rows; no proof of actual wagers"}
    out["status"] = "REVIEWED" if rows else "AWAITING_MATCHED_FINALS"
    return out


def read_csv(path):
    with Path(path).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prediction", required=True, type=Path)
    ap.add_argument("--scores", required=True, type=Path)
    ap.add_argument("--boxes", required=True, type=Path)
    ap.add_argument("--annotations", required=True, type=Path)
    ap.add_argument("--execution", type=Path)
    args = ap.parse_args()
    execution = json.loads(args.execution.read_text()).get("rows", []) if args.execution else []
    report = analyze(json.loads(args.prediction.read_text()), read_csv(args.scores),
                     read_csv(args.boxes), json.loads(args.annotations.read_text()).get("events", []),
                     execution)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
