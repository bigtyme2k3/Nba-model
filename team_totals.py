"""Read-only derived team-score forecasts and historical accuracy.

A game total T and signed home margin M imply home=(T+M)/2 and
away=(T-M)/2. A posted home spread L implies market margin -L;
these market-derived numbers are NOT observed team-total quotes.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from math import isfinite
from zoneinfo import ZoneInfo

from teams import TEAM_NAMES, normalize_team

EASTERN = ZoneInfo("America/New_York")
PHASES = ("EARLY", "ADJUSTED")
DEFENSE_GROUPS = ("TOP_10", "MIDDLE_10", "BOTTOM_10", "UNRANKED")
METHOD = "DERIVED_GAME_TOTAL_AND_HOME_MARGIN_RESEARCH_ONLY"


def number(value):
    if isinstance(value, bool):
        return None
    try:
        val = float(value)
        return val if isfinite(val) else None
    except (TypeError, ValueError, OverflowError):
        return None


def team_score_pair(total, home_margin):
    total, margin = number(total), number(home_margin)
    if total is None or margin is None or total <= 0 or abs(margin) > total:
        return None
    return {"home": round((total + margin) / 2, 6),
            "away": round((total - margin) / 2, 6)}


def derived_totals(model_total, model_margin, market_total, market_home_line):
    line = number(market_home_line)
    return {"model": team_score_pair(model_total, model_margin),
            "market_implied": team_score_pair(market_total, -line if line is not None else None)}


def game_team_totals(game):
    spread, totals = game.get("spread") or {}, game.get("totals") or {}
    return derived_totals(totals.get("pred"), spread.get("pred"), totals.get("line"), spread.get("posted_line"))


def stamp(value):
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return d if d.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def pretip(row):
    generated, recorded, tip = (stamp(row.get(k)) for k in
                                ("prediction_generated_at", "recorded_at_utc", "tip"))
    return (None not in (generated, recorded, tip) and generated <= recorded < tip
            and tip.astimezone(EASTERN).date().isoformat() == row.get("date"))


def valid_final(value):
    # Only completed, finite, positive scores for two NBA teams.
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        return None
    scores = tuple(number(v) for v in value)
    if None in scores or min(scores) <= 0 or scores[0] == scores[1]:
        return None
    return scores


def defense_ranks(finals, day, season_start):
    """Rank opponents by strictly earlier points allowed/game, not defensive rating.

    Use only the same clean-era season window and require all 30 clubs to
    have at least five games, making top/middle/bottom thirds comparable.
    Ties share rank (competition ranking).
    """
    allowed = defaultdict(list)
    teams = set(TEAM_NAMES)
    for key, values in finals.items():
        date, away, home = key.split("|", 2)
        scores = valid_final(values)
        if not (season_start <= date < day) or not scores or home not in teams or away not in teams or home == away:
            continue
        hs, aws = scores
        allowed[home].append(aws)
        allowed[away].append(hs)
    if any(len(allowed[t]) < 5 for t in teams):
        return {}
    averages = {t: sum(allowed[t]) / len(allowed[t]) for t in teams}
    return {t: 1 + sum(v < avg for v in averages.values()) for t, avg in averages.items()}


def defense_group(rank):
    if rank is None:
        return "UNRANKED"
    return "TOP_10" if rank <= 10 else "MIDDLE_10" if rank <= 20 else "BOTTOM_10"


def avg(values):
    return round(sum(values) / len(values), 4) if values else None


def summarize(rows):
    matched = [r for r in rows if r["market_implied"] is not None]
    graded = [r for r in matched if r["direction_correct"] is not None]
    correct = sum(r["direction_correct"] for r in graded)
    return {
        "team_games": len(rows), "dates": len({r["date"] for r in rows}),
        "model_mae": avg([r["model_error"] for r in rows]),
        "model_bias": avg([r["model"] - r["actual"] for r in rows]),
        "matched_team_games": len(matched),
        "matched_model_mae": avg([r["model_error"] for r in matched]),
        "market_implied_mae": avg([r["market_error"] for r in matched]),
        "directions_graded": len(graded), "directions_correct": correct,
        "direction_rate": round(correct / len(graded), 4) if graded else None,
    }


def phase_team_totals(rows, finals, season_start):
    """Return aggregate report plus qualified per-game details keyed by row index.

    Keep phases separate. Select the first archived row per canonical game/phase;
    never replace an absent/invalid early observation with a later duplicate.
    Require an observed pre-tip timestamp and an actual final score.
    """
    teams = set(TEAM_NAMES)
    seen, excluded, ranks = set(), Counter(), {}
    all_rows = []
    per_game = {}
    for i, row in enumerate(rows):
        day, phase = row.get("date"), row.get("phase")
        if not isinstance(day, str) or day < season_start or phase not in PHASES:
            excluded["out_of_scope"] += 1
            continue
        away, home = (normalize_team(str(row.get(k) or "")) for k in ("away", "home"))
        if away not in teams or home not in teams or away == home:
            excluded["invalid_teams"] += 1
            continue
        key = f"{day}|{away}|{home}"
        unique = (phase, key)
        if unique in seen:
            excluded["duplicate"] += 1
            continue
        seen.add(unique)
        if not pretip(row):
            excluded["unverified_pretip"] += 1
            continue
        actual = valid_final(finals.get(key))
        if actual is None:
            excluded["no_valid_final"] += 1
            continue
        derived = derived_totals(row.get("pred_total"), row.get("pred_home_margin"),
                                 row.get("market_total"), row.get("market_home_line"))
        model, market = derived["model"], derived["market_implied"]
        if model is None:
            excluded["missing_model_pair"] += 1
            continue
        if day not in ranks:
            ranks[day] = defense_ranks(finals, day, season_start)
        pair = {}
        for side, team, opp, score in (("home", home, away, actual[0]), ("away", away, home, actual[1])):
            mp = market[side] if market is not None else None
            pred = model[side]
            delta = round(pred - mp, 6) if mp is not None else None
            actual_delta = round(score - mp, 6) if mp is not None else None
            directional = (delta > 0) == (actual_delta > 0) if delta not in (None, 0) and actual_delta not in (None, 0) else None
            rank = ranks[day].get(opp)
            item = {"date": day, "phase": phase, "team": team, "opponent": opp, "venue": side,
                    "model": pred, "market_implied": mp, "actual": score,
                    "model_error": round(abs(pred - score), 6),
                    "market_error": round(abs(mp - score), 6) if mp is not None else None,
                    "direction_correct": directional, "opponent_defense_rank": rank,
                    "opponent_defense_group": defense_group(rank)}
            pair[side] = item
            all_rows.append(item)
        per_game[i] = pair
    latest = max((r["date"] for r in all_rows), default=None)
    phases = {}
    for phase in PHASES:
        cohort = [r for r in all_rows if r["phase"] == phase]
        phases[phase] = {
            **summarize(cohort),
            "latest_date": summarize([r for r in cohort if r["date"] == latest]),
            "by_venue": {side: summarize([r for r in cohort if r["venue"] == side]) for side in ("home", "away")},
            "by_opponent_defense": {group: summarize([r for r in cohort if r["opponent_defense_group"] == group])
                                    for group in DEFENSE_GROUPS},
            "by_team": {team: summarize([r for r in cohort if r["team"] == team]) for team in sorted({r["team"] for r in cohort})},
        }
    report = {"method": METHOD, "direct_team_total_quotes": False, "season_from": season_start,
              "first_date": min((r["date"] for r in all_rows), default=None), "latest_date": latest,
              "archive_rows": len(rows), "excluded_game_phases": dict(excluded), "phases": phases}
    return report, per_game
