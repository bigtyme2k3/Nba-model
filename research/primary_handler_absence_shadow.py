"""No-cost retrospective assist-leader absence proxy; no tracking, API calls or live changes.

Only a frozen recipient-specific OUT vacancy flag can activate the challenger.
Historical box assists are a proxy for creation, not potential assists or touches.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

from game_markets import priced_evidence
from minutes_calibration import box_index, game_key, norm, number, stamp, truth

EASTERN = ZoneInfo("America/New_York")
FAMILY = "705947d1fed79a1a9f1ae95ec678d0e35882864f55a099b90638ecd0831542ff"
EPOCH = "NBA_V1_CLEAN_2026-10-27"
START, END = "2026-11-16", "2026-12-14"
HISTORY_START = "2026-10-27"
LAG = 2
WINDOW = 10
MIN_GAMES, MIN_MINUTES = 5, 100
MIN_LEADER_APG, MIN_LEAD = 4.0, 0.5
SPLIT_GAMES, SPLIT_MINUTES, PRIOR_MINUTES = 2, 60, 180
ARMS = ("v1", "v2", "market_line", "raw_rate", "absence_rate")


def team(row):
    return norm(str(row.get("team_location", "")) + " " + str(row.get("team_name", "")))


def played(row):
    m, a = number(row.get("minutes")), number(row.get("ast"))
    return str(row.get("did_not_play", "")).strip().lower() in {"false", "0", "no"} and (
        m is not None and 0 < m <= 70 and a is not None and 0 <= a and a.is_integer())


def dnp(row):
    return str(row.get("did_not_play", "")).strip().lower() in {"true", "1", "yes"}


def totals(rows):
    return sum(number(r["ast"]) for r in rows), sum(number(r["minutes"]) for r in rows)


def _read(path):
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def load_day(root, day):
    raw = root / "data/raw"
    bp, sp = raw / f"result_player_box_{day}.csv", raw / f"scores_{day}.csv"
    if not bp.is_file() or not sp.is_file():
        return [], {}
    fs = defaultdict(list)
    for s in _read(sp):
        if s.get("game_date") == day and s.get("game_id") and (truth(s.get("is_final")) or s.get("status") == "STATUS_FINAL"):
            fs[s["game_id"]].append(s)
    finals = {g: v[0] for g, v in fs.items() if len(v) == 1}
    groups = defaultdict(list)
    invalid_games = set()
    for b in _read(bp):
        gid = b.get("game_id")
        if b.get("game_date") != day or gid not in finals:
            continue
        side = b.get("home_away")
        if not b.get("player_id") or not norm(b.get("player_name")) or side not in {"away", "home"} or team(b) != norm(finals[gid].get(side + "_team")):
            invalid_games.add(gid)
            continue
        groups[(gid, b["player_id"])].append(b)
    invalid_games |= {g for (g, _), v in groups.items() if len(v) != 1}
    valid = [v[0] for (g, _), v in groups.items() if g not in invalid_games]
    sides = defaultdict(set)
    for b in valid:
        if played(b):
            sides[b["game_id"]].add(b["home_away"])
    valid = [b for b in valid if sides[b["game_id"]] == {"home", "away"}]
    return valid, {g: s for g, s in finals.items() if g not in invalid_games and sides[g] == {"home", "away"}}


class History:
    def __init__(self, boxes):
        self.by_name = defaultdict(list)
        self.by_team_game = defaultdict(lambda: defaultdict(list))
        for b in boxes:
            self.by_name[norm(b["player_name"])].append(b)
            self.by_team_game[team(b)][(b["game_date"], b["game_id"])].append(b)

    def features(self, forecast):
        gen, tip = stamp(forecast.get("prediction_generated_at_utc")), stamp(forecast.get("commence_time"))
        slate = forecast["date"]
        if not gen or not tip or gen >= tip or gen.astimezone(EASTERN).date().isoformat() != slate or tip.astimezone(EASTERN).date().isoformat() != slate:
            return None, "INVALID_PRETIP"
        cutoff = (date.fromisoformat(slate) - timedelta(days=LAG)).isoformat()
        prior = [b for b in self.by_name.get(norm(forecast.get("player")), []) if played(b) and b["game_date"] <= cutoff]
        if not prior or len({b["player_id"] for b in prior}) != 1:
            return None, "PRIOR_IDENTITY"
        latest = max(prior, key=lambda b: b["game_date"])
        tn, pid = team(latest), latest["player_id"]
        if tn not in {norm(p) for p in forecast["game"].split(" @ ")}:
            return None, "PRIOR_TEAM"
        recent = sorted((key, rows) for key, rows in self.by_team_game[tn].items() if key[0] <= cutoff)[-WINDOW:]
        players = defaultdict(list)
        for _, rows in recent:
            for b in rows:
                if played(b):
                    players[b["player_id"]].append(b)
        ranked = []
        for identity, rs in players.items():
            ast, mins = totals(rs)
            if len(rs) >= MIN_GAMES and mins >= MIN_MINUTES and len({norm(b["player_name"]) for b in rs}) == 1:
                ranked.append((ast / len(rs), identity, rs[-1]["player_name"]))
        ranked.sort(reverse=True)
        if len(ranked) < 2 or ranked[0][0] < MIN_LEADER_APG or ranked[0][0] - ranked[1][0] < MIN_LEAD:
            return None, "NO_CLEAR_ASSIST_LEADER"
        leader_apg, leader_id, leader_name = ranked[0]
        if leader_id == pid:
            return None, "RECIPIENT_IS_LEADER"
        donor_names = {norm(v) for v in str(forecast.get("vacancy_sources") or "").split("|") if norm(v)}
        if norm(leader_name) not in donor_names:
            return None, "OTHER_OR_NO_RECORDED_PRIMARY_VACANCY"
        recipients = players.get(pid, [])
        ast, mins = totals(recipients)
        if len(recipients) < MIN_GAMES or mins < MIN_MINUTES:
            return None, "INSUFFICIENT_RECIPIENT_HISTORY"
        with_rows, without_rows = [], []
        for _, rs in recent:
            rec = [b for b in rs if b["player_id"] == pid and played(b)]
            donor = [b for b in rs if b["player_id"] == leader_id]
            if len(rec) != 1 or len(donor) != 1:
                continue  # missing roster row is not evidence of an absence
            if dnp(donor[0]):
                without_rows.append(rec[0])
            elif played(donor[0]):
                with_rows.append(rec[0])
        aa, am = totals(without_rows)
        wa, wm = totals(with_rows)
        supported = len(with_rows) >= SPLIT_GAMES and len(without_rows) >= SPLIT_GAMES and min(am, wm) >= SPLIT_MINUTES
        rate = ast / mins
        return {"player_id": pid, "team": tn, "leader_id": leader_id, "leader_name": leader_name,
                "leader_apg": leader_apg, "cutoff": cutoff, "rate": rate,
                "with_games": len(with_rows), "with_minutes": wm, "with_rate": wa / wm if wm else None,
                "without_games": len(without_rows), "without_minutes": am, "without_rate": aa / am if am else None,
                "supported": supported, "absence_rate": (aa + PRIOR_MINUTES * rate) / (am + PRIOR_MINUTES) if supported else None}, None


def forecast_row(f, history):
    if not priced_evidence(f) or f.get("outcome") not in {"WIN", "LOSS"} or f.get("decision") not in {"BET", "PASS"}:
        return None, "NOT_GRADED_PRICED"
    graded, tip = stamp(f.get("graded_at_utc")), stamp(f.get("commence_time"))
    if not graded or not tip or graded <= tip:
        return None, "INVALID_GRADE_TIMESTAMP"
    pm, v1, v2, line = (number(f.get(k)) for k in ("projected_minutes", "projection", "v2_projection", "line"))
    if any(v is None or v < 0 for v in (pm, v1, v2, line)) or not 0 < pm <= 48:
        return None, "INVALID_PROJECTION"
    x, reason = history.features(f)
    if reason:
        return None, reason
    return {"date": f["date"], "game": f["game"], "player": f["player"],
            "features": x, "predictions": {"v1": v1, "v2": v2, "market_line": line, "raw_rate": pm*x["rate"],
                                          "absence_rate": pm*x["absence_rate"] if x["supported"] else None}}, None


def grade(f, row, indexed, finals, day_rows):
    b = indexed.get(game_key(f["game"], f["player"]))
    x = row["features"]
    if not b or b["game_id"] not in finals or not played(b) or (b["player_id"], team(b)) != (x["player_id"], x["team"]):
        return None, "MISSING_OR_MISMATCHED_FINAL"
    actual = number(b["ast"])
    line = row["predictions"]["market_line"]
    if actual != number(f.get("actual")) or actual == line or (actual > line if f["side"] == "OVER" else actual < line) != (f["outcome"] == "WIN"):
        return None, "STAT_OR_GRADE_MISMATCH"
    donor = [p for p in day_rows if p["game_id"] == b["game_id"] and p["player_id"] == x["leader_id"] and team(p) == x["team"]]
    status = "UNKNOWN"
    if len(donor) == 1:
        status = "DNP" if dnp(donor[0]) else "PLAYED" if played(donor[0]) else "UNKNOWN"
    return {**row, "actual": actual, "game_id": b["game_id"], "leader_final_status": status}, None


def metrics(rows, arms):
    return {a: {"mae": mean(abs(r["predictions"][a] - r["actual"]) for r in rows),
                "bias": mean(r["predictions"][a] - r["actual"] for r in rows)} for a in arms} if rows else {}


def paired_bootstrap(rows, arm, control, draws=2000):
    by_day = defaultdict(list)
    for r in rows:
        by_day[r["date"]].append(abs(r["predictions"][arm] - r["actual"]) - abs(r["predictions"][control] - r["actual"]))
    days = sorted(by_day)
    if len(days) < 2:
        return None
    # Resample entire slate blocks, preserving correlated observations within a slate.
    rng = random.Random(20261216)
    vals = []
    for _ in range(draws):
        selected = [d for _ in days for d in by_day[rng.choice(days)]]
        vals.append(mean(selected))
    vals.sort()
    return {"delta_mae": mean(v for rs in by_day.values() for v in rs), "ci95": [vals[int(.025*draws)], vals[int(.975*draws)-1]], "dates": len(days)}


def collect(root):
    dates = {}
    history = []
    raw = root / "data/raw"
    first, last = date.fromisoformat(HISTORY_START), date.fromisoformat(END)
    no_score_empty_boxes = []
    final_games = 0
    for i in range((last - first).days + 1):
        day = (first + timedelta(days=i)).isoformat()
        bp, sp = raw / f"result_player_box_{day}.csv", raw / f"scores_{day}.csv"
        if not bp.is_file():
            raise ValueError(f"missing historical box artifact: {day}")
        if not sp.is_file():
            if _read(bp):
                raise ValueError(f"missing score artifact for nonempty boxes: {day}")
            no_score_empty_boxes.append(day)
            continue
        expected = {row["game_id"] for row in _read(sp) if row.get("game_date") == day and
                    (truth(row.get("is_final")) or row.get("status") == "STATUS_FINAL")}
        rows, finals = load_day(root, day)
        if set(finals) != expected:
            raise ValueError(f"final game box coverage mismatch: {day}")
        final_games += len(finals)
        dates[day] = (box_index(rows, day), finals, rows)
        history.extend(rows)
    h = History(history)
    groups = defaultdict(list)
    with (root / "data/history/nba_forward_predictions.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            f = json.loads(line)
            if f.get("market") == "PROP" and f.get("stat") == "AST" and f.get("model_family_id") == FAMILY and f.get("evidence_epoch") == EPOCH and START <= f.get("date", "") <= END:
                groups[(f["date"], *game_key(f.get("game"), f.get("player")))].append(f)
    coverage = Counter(candidate_rows=sum(map(len, groups.values())))
    rows = []
    for _, fs in sorted(groups.items()):
        if len(fs) != 1:
            coverage["AMBIGUOUS_FORECAST"] += len(fs)
            continue
        f = fs[0]
        row, reason = forecast_row(f, h)
        if not reason:
            row, reason = grade(f, row, *dates.get(f["date"], ({}, {}, [])))
        if reason:
            coverage[reason] += 1
        else:
            rows.append(row)
    supported = [r for r in rows if r["features"]["supported"]]
    coverage["primary_vacancy_matched"] = len(rows)
    coverage["supported_split"] = len(supported)
    # An absence candidate is counted only when it has historical explicit-DNP and
    # played support; no imputation/filling of unsupported predictions.
    return {"status": "DISCOVERY_ONLY", "scope": "existing ESPN boxes and first observed pretip forecasts; no tracking data",
            "start": START, "end": END, "family": FAMILY, "epoch": EPOCH, "coverage": dict(coverage),
            "box_history_start": HISTORY_START, "validated_scoreboard_final_games": final_games,
            "empty_box_dates_without_score_artifact": no_score_empty_boxes,
            "candidate_dates": len({k[0] for k in groups}), "primary_vacancy_dates": len({r["date"] for r in rows}),
            "supported_dates": len({r["date"] for r in supported}),
            "supported_leaders": len({r["features"]["leader_id"] for r in supported}), "primary_vacancy_metrics": metrics(rows, ARMS[:-1]),
            "leader_target_status": dict(Counter(r["leader_final_status"] for r in rows)),
            "supported_metrics": metrics(supported, ARMS),
            "paired_vs_raw_rate": paired_bootstrap(supported, "absence_rate", "raw_rate"),
            "paired_vs_v2": paired_bootstrap(supported, "absence_rate", "v2"),
            "promotion_allowed": False, "rows": rows}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", required=True, type=Path)
    args = p.parse_args()
    print(json.dumps(collect(args.root), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
