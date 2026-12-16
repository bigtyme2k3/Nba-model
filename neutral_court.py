"""Explicit neutral-site metadata and prediction-only sensitivity tests.

Do not infer a neutral site from a tournament label, arena name or conferences.
The existing models were trained with designated home/away fields; the symmetric
counterfactual is a research estimate, not a trained neutral-site model.
"""
from __future__ import annotations

import math
from copy import deepcopy

POLICY = "NEUTRAL_ORIENTATION_SENSITIVITY_SHADOW_ONLY"
TRAVEL_KEYS = ("long_travel", "east_to_west", "west_to_east")
SIDE_FIELDS = ("rest_days", "b2b", "3in4", "game_num", "vac_value", "vac_minutes", "out")


def venue_context(competition):
    """Only an explicit JSON boolean is trusted for site classification."""
    raw = competition.get("neutralSite")
    venue = competition.get("venue") or {}
    if not isinstance(venue, dict):
        venue = {}
    address = venue.get("address") or {}
    if not isinstance(address, dict):
        address = {}
    return {
        "site": "NEUTRAL" if raw is True else "DESIGNATED_HOME" if raw is False else "UNKNOWN",
        "source": "ESPN_COMPETITION_NEUTRAL_SITE" if isinstance(raw, bool) else "UNVERIFIED",
        "venue": venue.get("fullName"),
        "city": address.get("city"),
        "state": address.get("state"),
    }


def confirmed_neutral(context):
    return (context.get("site") == "NEUTRAL"
            and context.get("source") == "ESPN_COMPETITION_NEUTRAL_SITE")


def finite(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError, OverflowError):
        return None


def suppressed_travel_context(ctx):
    """Ablation only: zero is not a claim that neither team traveled."""
    out = deepcopy(ctx)
    for key in TRAVEL_KEYS:
        out[key] = 0
    return out


def swapped_context(ctx):
    """Keep each physical team's rest, injuries and game number with that team."""
    out = deepcopy(ctx)
    for field in SIDE_FIELDS:
        h, a = "home_" + field, "away_" + field
        if h in ctx:
            out[a] = deepcopy(ctx[h])
        else:
            out.pop(a, None)
        if a in ctx:
            out[h] = deepcopy(ctx[a])
        else:
            out.pop(h, None)
    return out


def pair(original, reversed_value, sign=1, digits=2):
    a, b = finite(original), finite(reversed_value)
    if a is None or b is None:
        return None
    return round((a + sign * b) / 2, digits)


def game_sensitivity(home, away, ctx, site, spread_predict, total_predict):
    """Use already-loaded predictor callbacks, never markets or live collectors."""
    if not confirmed_neutral(site):
        return None
    normal = suppressed_travel_context(ctx)
    swapped = swapped_context(normal)
    spread_a, spread_b = spread_predict(home, away, normal), spread_predict(away, home, swapped)
    total_a, total_b = total_predict(home, away, normal), total_predict(away, home, swapped)
    return {"policy": POLICY, "eligible": False,
            "travel_policy": "CONFERENCE_PROXY_SUPPRESSED_NOT_ACTUAL_TRAVEL",
            "spread_designated_orientation": finite(spread_a),
            "spread_reversed_in_original_orientation": -float(spread_b) if finite(spread_b) is not None else None,
            "spread_symmetric": pair(spread_a, spread_b, sign=-1),
            "total_designated_orientation": finite(total_a),
            "total_reversed_orientation": finite(total_b),
            "total_symmetric": pair(total_a, total_b)}


def prop_sensitivity(row, feature_names, predict):
    """Average predictions at the two trained binary feature settings.

    No 0.5 feature extrapolation and no change to minutes/rest/usage/opponent.
    predict accepts a feature-row dictionary and returns the numeric projection.
    """
    if "is_home" not in feature_names or row.get("is_home") not in (0, 1):
        return None
    at_home, away = deepcopy(row), deepcopy(row)
    at_home["is_home"], away["is_home"] = 1, 0
    h, a = finite(predict(at_home)), finite(predict(away))
    return {"policy": POLICY, "eligible": False, "home_feature_projection": h,
            "away_feature_projection": a, "symmetric_projection": pair(h, a)}
