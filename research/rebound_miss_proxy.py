"""Read-only rebound projection control: team missed FGs are a proxy, not tracking."""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from game_markets import priced_evidence  # noqa: E402
from minutes_calibration import game_key, norm, number, pretip, stamp, truth  # noqa: E402

WINDOW = 10
MIN_GAMES = 5
MIN_MINUTES = 100
LAG = 2
M2_WEIGHT = .25
FREEZE_FROM = "2026-12-17"
ARMS = ("v1", "v2", "line", "v1_m2", "rate_v1_minutes", "rate_m2", "miss_proxy_m2")


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def integer(value):
    v = number(value)
    return v if v is not None and v >= 0 and v.is_integer() else None


def team_name(row):
    return norm((row.get("team_location") or "") + " " + (row.get("team_name") or ""))


def complete_game(score, rows, day):
    """Reject whole games with incomplete or ambiguous shooting/rotation boxes."""
    if score.get("game_date") != day or not (
        truth(score.get("is_final")) or score.get("status") == "STATUS_FINAL"
    ):
        return None
    teams = [norm(score.get(s + "_team")) for s in ("away", "home")]
    if not all(teams) or teams[0] == teams[1]:
        return None
    gid = score.get("game_id")
    ids, active, totals = set(), [], {}
    for side, team in zip(("away", "home"), teams):
        minutes, pts, misses = 0., 0., 0.
        n = 0
        for r in rows:
            if r.get("home_away") != side:
                continue
            pid = r.get("player_id")
            if (not pid or pid in ids or r.get("game_id") != gid or r.get("game_date") != day
                    or team_name(r) != team or not norm(r.get("player_name"))):
                return None
            ids.add(pid)
            m = number(r.get("minutes"))
            if truth(r.get("did_not_play")):
                if m is not None and m != 0:
                    return None
                continue
            if m is None or not 0 <= m <= 70:
                return None
            p, fga, fgm, reb, oreb, dreb = (
                integer(r.get(k)) for k in ("pts", "fg_att", "fg_made", "reb", "oreb", "dreb"))
            if any(v is None for v in (p, fga, fgm, reb, oreb, dreb)) or fgm > fga or oreb + dreb != reb:
                return None
            if m == 0 and (p or fga or reb):
                return None
            minutes += m
            pts += p
            misses += fga - fgm
            if m > 0:
                n += 1
                active.append({"date": day, "game_id": gid, "id": pid,
                               "name": norm(r["player_name"]), "team": team,
                               "minutes": m, "reb": reb, "oreb": oreb, "dreb": dreb})
        # Rounded individual ESPN minutes can differ from exact team totals.
        # Regulation = 240 player minutes; each OT adds 25.
        dur = 48 + 5 * max(0, round((minutes - 240) / 25))
        if n < 5 or abs(minutes - 5 * dur) > 4 or pts != integer(score.get(side + "_score")) or misses <= 0:
            return None
        totals[team] = (misses, dur)
    if len(ids) != len(rows) or totals[teams[0]][1] != totals[teams[1]][1]:
        return None
    game = score["away_team"] + " @ " + score["home_team"]
    logs = []
    for team, opp in (teams, teams[::-1]):
        own, dur = totals[team]
        opposing, _ = totals[opp]
        logs.append({"date": day, "game_id": gid, "team": team, "duration": dur,
                     "own_misses": own, "opp_misses": opposing})
        for r in active:
            if r["team"] == team:
                r.update(own_miss_rate=own / dur, opp_miss_rate=opposing / dur, game=game)
    return active, logs


def load_history(root, end):
    raw = root / "data/raw"
    appearances, team_games, coverage = [], [], Counter()
    for path in sorted(raw.glob("result_player_box_*.csv")):
        day = path.stem.removeprefix("result_player_box_")
        if day > end:
            continue
        scorepath = raw / f"scores_{day}.csv"
        if not scorepath.is_file():
            coverage["box_dates_without_scores"] += 1
            continue
        scores, groups = defaultdict(list), defaultdict(list)
        for s in read_csv(scorepath):
            if s.get("game_id") and (truth(s.get("is_final")) or s.get("status") == "STATUS_FINAL"):
                scores[s["game_id"]].append(s)
        for row in read_csv(path):
            groups[row.get("game_id")].append(row)
        for gid, ss in sorted(scores.items()):
            coverage["final_games"] += 1
            result = complete_game(ss[0], groups[gid], day) if len(ss) == 1 else None
            if result is None:
                coverage["rejected_games"] += 1
            else:
                coverage["complete_games"] += 1
                a, g = result
                appearances.extend(a)
                team_games.extend(g)
    return History(appearances, team_games), dict(coverage)


class History:
    def __init__(self, appearances, games):
        self.by_name, self.by_team, self.actuals = defaultdict(list), defaultdict(list), defaultdict(list)
        for r in appearances:
            self.by_name[r["name"]].append(r)
            self.actuals[(r["date"], norm(r["game"]), r["name"])].append(r)
        for g in games:
            self.by_team[g["team"]].append(g)

    def features(self, forecast):
        generated = stamp(forecast.get("prediction_generated_at_utc"))
        if generated is None:
            return None, "INVALID_TIMESTAMPS"
        asof = min(date.fromisoformat(forecast["date"]), generated.astimezone(ZoneInfo("America/New_York")).date())
        cutoff = (asof - timedelta(days=LAG)).isoformat()
        prior = [r for r in self.by_name[norm(forecast.get("player"))] if r["date"] <= cutoff]
        if len({r["id"] for r in prior}) != 1:
            return None, "UNKNOWN_OR_AMBIGUOUS_PRIOR_PLAYER"
        recent = sorted(prior, key=lambda r: (r["date"], r["game_id"]))
        team = recent[-1]["team"]
        teams = [norm(x) for x in str(forecast.get("game") or "").split(" @ ")]
        if len(teams) != 2 or len(set(teams)) != 2 or team not in teams:
            return None, "PRIOR_TEAM_NOT_IN_MATCHUP"
        opp = teams[1] if teams[0] == team else teams[0]
        recent = [r for r in recent if r["team"] == team][-WINDOW:]
        minutes = sum(r["minutes"] for r in recent)
        if len(recent) < MIN_GAMES or minutes < MIN_MINUTES:
            return None, "INSUFFICIENT_PRIOR_MINUTES"

        def team_rates(t):
            games = sorted((g for g in self.by_team[t] if g["date"] <= cutoff),
                           key=lambda g: (g["date"], g["game_id"]))[-WINDOW:]
            if len(games) < MIN_GAMES:
                return None
            dur = sum(g["duration"] for g in games)
            return sum(g["own_misses"] for g in games) / dur, sum(g["opp_misses"] for g in games) / dur

        tr, op = team_rates(team), team_rates(opp)
        if tr is None or op is None:
            return None, "INSUFFICIENT_TEAM_HISTORY"
        own_expected, opp_expected = (tr[0] + op[1]) / 2, (op[0] + tr[1]) / 2
        # Exposure approximates misses during minutes played using full-game
        # miss rates. It cannot tell whether a rebound was available or contested.
        own_exp = sum(r["minutes"] * r["own_miss_rate"] for r in recent)
        opp_exp = sum(r["minutes"] * r["opp_miss_rate"] for r in recent)
        if own_exp <= 0 or opp_exp <= 0:
            return None, "INVALID_MISS_EXPOSURE"
        oreb, dreb = sum(r["oreb"] for r in recent), sum(r["dreb"] for r in recent)
        return {"id": recent[-1]["id"], "team": team, "cutoff": cutoff,
                "games": len(recent), "minutes": minutes, "rate": (oreb + dreb) / minutes,
                "miss_adjusted_rate": oreb / own_exp * own_expected + dreb / opp_exp * opp_expected}, None


def forecast_row(r, history):
    if r.get("outcome") not in ("WIN", "LOSS"):
        return None, "NOT_BINARY_GRADED"
    if r.get("decision") not in ("BET", "PASS") or not priced_evidence(r):
        return None, "UNPRICED"
    tip, graded = stamp(r.get("commence_time")), stamp(r.get("graded_at_utc"))
    if not pretip(r.get("prediction_generated_at_utc"), r.get("commence_time")) or not graded or graded <= tip:
        return None, "INVALID_TIMESTAMPS"
    pm, base, v1, v2, line = (number(r.get(k)) for k in (
        "projected_minutes", "base_projected_minutes", "projection", "v2_projection", "line"))
    if any(v is None or v < 0 for v in (pm, base, v1, line)) or not 0 < pm <= 48 or not 0 < base <= 48:
        return None, "INVALID_PROJECTION"
    f, reason = history.features(r)
    if reason:
        return None, reason
    m2 = base + M2_WEIGHT * (pm - base)
    predictions = {"v1": v1, "v2": v2 if v2 is not None and v2 >= 0 else None, "line": line,
                   "v1_m2": v1 * m2 / pm, "rate_v1_minutes": f["rate"] * pm,
                   "rate_m2": f["rate"] * m2, "miss_proxy_m2": f["miss_adjusted_rate"] * m2}
    # Outcome join only after all prediction features have been computed.
    matches = history.actuals[(r["date"], *game_key(r.get("game"), r.get("player")))]
    if len(matches) != 1:
        return None, "MISSING_OR_AMBIGUOUS_FINAL"
    b = matches[0]
    if (b["id"], b["team"]) != (f["id"], f["team"]):
        return None, "IDENTITY_OR_TEAM_MISMATCH"
    actual = b["reb"]
    win = actual > line if r["side"] == "OVER" else actual < line
    if actual != number(r.get("actual")):
        if actual == line:
            return None, "ACTUAL_MISMATCH_WOULD_PUSH"
        if win != (r["outcome"] == "WIN"):
            return None, "ACTUAL_MISMATCH_WOULD_FLIP"
        return None, "ACTUAL_MISMATCH_SAME_GRADE"
    if actual == line or win != (r["outcome"] == "WIN"):
        return None, "STAT_OR_GRADE_MISMATCH"
    return {"date": r["date"], "actual": actual, "predictions": predictions}, None


def collect(root, start, end, epoch, family):
    history, box_coverage = load_history(root, end)
    groups = defaultdict(list)
    with (root / "data/history/nba_forward_predictions.jsonl").open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if (r.get("market") == "PROP" and r.get("stat") == "REB"
                and r.get("evidence_epoch") == epoch and r.get("model_family_id") == family
                and start <= str(r.get("date")) <= end):
                groups[(r["date"], *game_key(r.get("game"), r.get("player")))].append(r)
    counts, rows = Counter(), []
    for _, group in sorted(groups.items()):
        counts["candidate_rows"] += len(group)
        if len(group) != 1:
            counts["AMBIGUOUS_FORECAST"] += len(group)
            continue
        row, reason = forecast_row(group[0], history)
        if reason:
            counts[reason] += 1
        else:
            counts["included"] += 1
            rows.append(row)
    return rows, dict(counts), box_coverage


def paired(rows, arm, control, draws=2000):
    blocks = defaultdict(list)
    for r in rows:
        p, y = r["predictions"], r["actual"]
        blocks[r["date"]].append(abs(p[arm]-y)-abs(p[control]-y))
    blocks = [(sum(v), len(v)) for _, v in sorted(blocks.items())]
    delta = sum(s for s, _ in blocks)/sum(n for _, n in blocks)
    ci = None
    if len(blocks) >= 2:
        rng = random.Random(20261216)
        samples = []
        for _ in range(draws):
            selection = rng.choices(blocks, k=len(blocks))
            samples.append(sum(s for s, _ in selection)/sum(n for _, n in selection))
        samples.sort()
        ci = [samples[int(.025*(draws-1))], samples[int(.975*(draws-1))]]
    return {"delta_mae": delta, "ci95": ci}


def summarize(rows):
    if not rows:
        return {"n": 0}
    def metrics(rs, arm):
        e = [r["predictions"][arm]-r["actual"] for r in rs]
        return {"mae": mean(map(abs,e)), "bias": mean(e), "rmse": math.sqrt(mean(x*x for x in e))}
    v2 = [r for r in rows if r["predictions"]["v2"] is not None]
    return {"n": len(rows), "dates": len({r["date"] for r in rows}),
            "metrics": {a: metrics(rows,a) for a in ARMS if a != "v2"},
            "paired": {a: paired(rows,"miss_proxy_m2",a) for a in ("rate_m2","v1","line")},
            "v2_common": {"n": len(v2), "metrics": {a: metrics(v2,a) for a in ARMS} if v2 else {},
                          "paired": paired(v2,"miss_proxy_m2","v2") if v2 else None}}


def audit(root, start, end, epoch, family):
    if date.fromisoformat(start) > date.fromisoformat(end) or start < FREEZE_FROM <= end:
        raise ValueError("Invalid dates or mixed discovery and future dates")
    rows, coverage, boxes = collect(root, start, end, epoch, family)
    dates = sorted({r["date"] for r in rows})
    cut = dates[math.floor(.8*len(dates))] if len(dates) > 1 else None
    return {"policy": "SHADOW_REPLAY_ONLY", "period": "FUTURE_DATE_REPLAY" if start >= FREEZE_FROM else "DISCOVERY",
            "start": start, "end": end, "epoch": epoch, "family": family,
            "coverage": coverage, "box_coverage": boxes,
            "overall": summarize(rows),
            "early": summarize([r for r in rows if cut and r["date"] < cut]),
            "later": {"from": cut, **summarize([r for r in rows if cut and r["date"] >= cut])},
            "limitations": ["Missed FGs are full-game team context, not measured rebound chances, on-court misses or missed free throws.",
                            "Lagged final archives do not establish historical publication timestamps or revision history.",
                            "M2 scaling is diagnostic, not a change to its prospective study.",
                            "Discovery and future-date replay are not timestamp-certified prospective predictions; no calibrated probabilities or betting returns.",
                            "Selection requires complete priced/graded observations; no promotion authority."]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=ROOT)
    for k in ("start","end","epoch","family"):
        p.add_argument("--"+k, required=True)
    a = p.parse_args()
    print(json.dumps(audit(a.root,a.start,a.end,a.epoch,a.family),indent=2,allow_nan=False))


if __name__ == "__main__":
    main()
