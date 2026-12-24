"""
daily_runner.py — NBA Daily Pipeline Orchestrator
Runs all three models and writes predictions JSON.

Usage:
    python daily_runner.py
    python daily_runner.py --date 2026-11-05
    python daily_runner.py --date 2026-11-05 --out predictions/today.json
"""

import os, sys, json, pickle, argparse, warnings, math
import numpy as np
import pandas as pd
from datetime import date, datetime, timezone
warnings.filterwarnings("ignore")

# ── Paths (relative — works on GitHub Actions and any machine) ─────────────────
MODEL_DIR  = "models"
DATA_DIR   = "data/processed"
OUTPUT_DIR = "predictions"

os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(MODEL_DIR,  exist_ok=True)

# ── Import local modules ───────────────────────────────────────────────────────
sys.path.insert(0, ".")
from teams import EASTERN_CONFERENCE as EAST, WESTERN_CONFERENCE as WEST, TEAM_ABBR, normalize_team
from game_markets import select_offer, QUOTE_POLICY, V1_BOOKS
from prop_features import build_features as build_prop_features, VERSION as PROP_FEATURE_VERSION
from model_publication import artifact_id, model_family_id
from slate_injuries import assess_injury_feed
from qualification_audit import summarize_qualification
from team_box_matchups import BOX_METRICS, live_matchup_features
from neutral_court import venue_context, confirmed_neutral, game_sensitivity, prop_sensitivity

try:
    from totals_model import engineer_totals_features, TOTALS_FEATURES
except ImportError:
    print("[WARN] totals_model.py not found")
    engineer_totals_features = None
    TOTALS_FEATURES = []

try:
    from props_model import PROP_TARGETS
except ImportError:
    print("[WARN] props_model.py not found")
    PROP_TARGETS = ["pts","reb","ast","threes","pra"]

try:
    from kelly_sizing import size_all_bets
    KELLY_AVAILABLE = True
except ImportError:
    print("[WARN] kelly_sizing.py not found — no unit sizing")
    KELLY_AVAILABLE = False

from kelly_sizing import load_calibration, prop_model_probability
import team_availability
import quarter_records
from season_filters import nba_season_start_year

_PROP_CAL = load_calibration()
# Recorded on each prop so the ledger shows which shrink produced model_probability.
PROP_CALIBRATION_LABEL = (f"{_PROP_CAL['prop_price']:.2f}_model_edge_vs_no_vig_cap_01_75"
                          f"_{_PROP_CAL['sources']['prop_price'].lower()}")

# V2 prop challenger, shadow only: its prediction is recorded next to V1's as
# v2_pred and never changes a signal, price check or bet (see v2/README.md).
V2_SHADOW = {"bundle": None, "features": {}}


def load_v2_shadow(target_date, model_path="models/v2_props_models.pkl",
                   features_path="data/processed/v2_live_features.csv"):
    V2_SHADOW.update(bundle=None, features={})
    try:
        if not (os.path.exists(model_path) and os.path.exists(features_path)):
            return
        feats = pd.read_csv(features_path)
        if feats.empty or str(feats["target_date"].iloc[0]) != str(target_date):
            print("  [V2 shadow] live features are not for this date — skipped")
            return
        # Absence features need a verified injury feed: with an unverified one V2 would
        # assume every regular plays, which biases its projections down.
        if not bool(feats["injury_feed_healthy"].iloc[0]):
            print("  [V2 shadow] injury feed unverified — skipped")
            return
        with open(model_path, "rb") as fh:
            V2_SHADOW["bundle"] = pickle.load(fh)
        norm = lambda n: " ".join(str(n or "").lower().replace(".", "").replace("'", "").split())
        V2_SHADOW["features"] = {norm(r["player"]): r for r in feats.to_dict("records")}
        print(f"  [V2 shadow] {V2_SHADOW['bundle'].get('version')} · {len(feats)} players")
    except Exception as exc:
        print(f"  [WARN] V2 shadow unavailable: {exc}")
        V2_SHADOW.update(bundle=None, features={})


def v2_shadow_prediction(player, target, v1_row):
    bundle = V2_SHADOW["bundle"]
    if not bundle or target not in bundle.get("models", {}):
        return None
    norm = " ".join(str(player or "").lower().replace(".", "").replace("'", "").split())
    extra = V2_SHADOW["features"].get(norm)
    if extra is None:
        return None
    try:
        feats = bundle["features"][target]
        row = {**{k: extra.get(k) for k in feats}, **{k: v for k, v in v1_row.items() if k in feats}}
        X = pd.DataFrame([row], columns=feats).astype(float)
        return round(float(bundle["models"][target].predict(X)[0]), 2)
    except Exception:
        return None

try:
    from scrape_refs import get_crew_stats
    REFS_AVAILABLE = True
except ImportError:
    REFS_AVAILABLE = False

try:
    from scrape_injuries import apply_injury_adjustments
    INJURIES_AVAILABLE = True
except ImportError:
    INJURIES_AVAILABLE = False

try:
    from opportunity_redistribution import build_opportunity_adjustments
    OPPORTUNITY_AVAILABLE = True
except ImportError:
    OPPORTUNITY_AVAILABLE = False


# ── Team metadata ──────────────────────────────────────────────────────────────
# Seed values only — replace with real season-to-date stats once collect_stats.py /
# merge_data.py have built up data/processed/master_all.csv. Net rating tiers here
# are illustrative, not live numbers.
CURRENT_TEAM_STATS = {
    "Boston Celtics":          {"net_rtg": 7.8,"ortg":119,"drtg":111,"pace":98,"ts_pct":0.594},
    "Oklahoma City Thunder":   {"net_rtg": 8.5,"ortg":120,"drtg":111,"pace":100,"ts_pct":0.590},
    "Denver Nuggets":          {"net_rtg": 6.9,"ortg":121,"drtg":114,"pace":98,"ts_pct":0.598},
    "Cleveland Cavaliers":     {"net_rtg": 5.2,"ortg":119,"drtg":114,"pace":97,"ts_pct":0.585},
    "New York Knicks":         {"net_rtg": 4.6,"ortg":117,"drtg":112,"pace":96,"ts_pct":0.582},
    "Minnesota Timberwolves":  {"net_rtg": 4.0,"ortg":115,"drtg":111,"pace":98,"ts_pct":0.570},
    "Los Angeles Lakers":      {"net_rtg": 3.6,"ortg":117,"drtg":113,"pace":99,"ts_pct":0.578},
    "Milwaukee Bucks":         {"net_rtg": 3.2,"ortg":117,"drtg":114,"pace":99,"ts_pct":0.575},
    "Houston Rockets":         {"net_rtg": 2.4,"ortg":114,"drtg":112,"pace":99,"ts_pct":0.565},
    "Orlando Magic":           {"net_rtg": 2.1,"ortg":112,"drtg":110,"pace":97,"ts_pct":0.556},
    "Indiana Pacers":          {"net_rtg": 1.8,"ortg":118,"drtg":116,"pace":101,"ts_pct":0.583},
    "Golden State Warriors":   {"net_rtg": 1.5,"ortg":115,"drtg":114,"pace":99,"ts_pct":0.573},
    "LA Clippers":             {"net_rtg": 1.2,"ortg":114,"drtg":113,"pace":97,"ts_pct":0.567},
    "Dallas Mavericks":        {"net_rtg": 0.9,"ortg":114,"drtg":113,"pace":98,"ts_pct":0.568},
    "Sacramento Kings":        {"net_rtg": 0.6,"ortg":115,"drtg":115,"pace":99,"ts_pct":0.572},
    "Miami Heat":              {"net_rtg":-0.5,"ortg":113,"drtg":114,"pace":97,"ts_pct":0.562},
    "Phoenix Suns":            {"net_rtg":-0.8,"ortg":114,"drtg":115,"pace":98,"ts_pct":0.566},
    "Philadelphia 76ers":      {"net_rtg":-1.0,"ortg":113,"drtg":114,"pace":98,"ts_pct":0.560},
    "Atlanta Hawks":           {"net_rtg":-1.4,"ortg":114,"drtg":116,"pace":101,"ts_pct":0.563},
    "Chicago Bulls":           {"net_rtg":-1.8,"ortg":113,"drtg":115,"pace":100,"ts_pct":0.558},
    "San Antonio Spurs":       {"net_rtg":-2.0,"ortg":112,"drtg":114,"pace":99,"ts_pct":0.555},
    "Memphis Grizzlies":       {"net_rtg":-2.3,"ortg":112,"drtg":114,"pace":100,"ts_pct":0.554},
    "New Orleans Pelicans":    {"net_rtg":-3.2,"ortg":110,"drtg":113,"pace":99,"ts_pct":0.548},
    "Toronto Raptors":         {"net_rtg":-3.6,"ortg":110,"drtg":114,"pace":98,"ts_pct":0.546},
    "Brooklyn Nets":           {"net_rtg":-4.1,"ortg":109,"drtg":113,"pace":98,"ts_pct":0.542},
    "Portland Trail Blazers":  {"net_rtg":-4.5,"ortg":109,"drtg":114,"pace":99,"ts_pct":0.540},
    "Detroit Pistons":         {"net_rtg":-2.8,"ortg":111,"drtg":114,"pace":98,"ts_pct":0.552},
    "Utah Jazz":               {"net_rtg":-6.5,"ortg":109,"drtg":116,"pace":100,"ts_pct":0.538},
    "Charlotte Hornets":       {"net_rtg":-6.8,"ortg":108,"drtg":115,"pace":98,"ts_pct":0.534},
    "Washington Wizards":      {"net_rtg":-7.5,"ortg":107,"drtg":115,"pace":99,"ts_pct":0.530},
}

TEAM_ROLLING = {t: {"roll5": s["net_rtg"] * 1.1, "roll10": s["net_rtg"] * 0.9,
                     "roll_pts": s["ortg"], "roll_allowed": s["drtg"]}
                 for t, s in CURRENT_TEAM_STATS.items()}

# A handful of recognizable current-rotation stars as demo props seeds.
# Real usage/roll5 numbers should come from data/processed/player_logs.csv once populated.
PLAYER_PROPS = {
    "Nikola Jokic":              {"team":"Denver Nuggets",         "pos":"C","mpg":34,"usage":0.300,"ts":0.640,
                                  "roll5_pts":28.0,"roll5_reb":12.5,"roll5_ast":9.5,"roll5_threes":1.0},
    "Shai Gilgeous-Alexander":   {"team":"Oklahoma City Thunder",  "pos":"G","mpg":34,"usage":0.320,"ts":0.620,
                                  "roll5_pts":31.5,"roll5_reb":5.2,"roll5_ast":6.2,"roll5_threes":1.6},
    "Giannis Antetokounmpo":     {"team":"Milwaukee Bucks",        "pos":"F","mpg":33,"usage":0.335,"ts":0.615,
                                  "roll5_pts":30.5,"roll5_reb":11.5,"roll5_ast":6.0,"roll5_threes":0.4},
    "Luka Doncic":               {"team":"Los Angeles Lakers",     "pos":"G","mpg":35,"usage":0.335,"ts":0.585,
                                  "roll5_pts":32.0,"roll5_reb":8.8,"roll5_ast":9.0,"roll5_threes":3.2},
    "Jayson Tatum":              {"team":"Boston Celtics",         "pos":"F","mpg":36,"usage":0.300,"ts":0.585,
                                  "roll5_pts":27.5,"roll5_reb":8.4,"roll5_ast":4.8,"roll5_threes":3.0},
    "Anthony Davis":             {"team":"Dallas Mavericks",       "pos":"F","mpg":34,"usage":0.290,"ts":0.590,
                                  "roll5_pts":24.5,"roll5_reb":11.5,"roll5_ast":3.2,"roll5_threes":0.4},
    "Victor Wembanyama":         {"team":"San Antonio Spurs",      "pos":"C","mpg":31,"usage":0.290,"ts":0.585,
                                  "roll5_pts":23.5,"roll5_reb":10.8,"roll5_ast":3.6,"roll5_threes":2.0},
    "Anthony Edwards":           {"team":"Minnesota Timberwolves", "pos":"G","mpg":36,"usage":0.310,"ts":0.575,
                                  "roll5_pts":27.0,"roll5_reb":5.6,"roll5_ast":4.6,"roll5_threes":3.4},
    "Donovan Mitchell":          {"team":"Cleveland Cavaliers",    "pos":"G","mpg":35,"usage":0.310,"ts":0.585,
                                  "roll5_pts":27.0,"roll5_reb":4.6,"roll5_ast":5.2,"roll5_threes":3.6},
    "Jalen Brunson":             {"team":"New York Knicks",        "pos":"G","mpg":35,"usage":0.305,"ts":0.585,
                                  "roll5_pts":27.5,"roll5_reb":3.6,"roll5_ast":7.2,"roll5_threes":2.4},
    "Devin Booker":              {"team":"Phoenix Suns",           "pos":"G","mpg":35,"usage":0.300,"ts":0.585,
                                  "roll5_pts":26.0,"roll5_reb":4.6,"roll5_ast":6.6,"roll5_threes":2.6},
    "Domantas Sabonis":          {"team":"Sacramento Kings",       "pos":"C","mpg":34,"usage":0.245,"ts":0.615,
                                  "roll5_pts":19.5,"roll5_reb":13.5,"roll5_ast":6.8,"roll5_threes":0.4},
    "Tyrese Haliburton":         {"team":"Indiana Pacers",         "pos":"G","mpg":33,"usage":0.235,"ts":0.590,
                                  "roll5_pts":18.5,"roll5_reb":3.8,"roll5_ast":9.8,"roll5_threes":2.6},
    "Kevin Durant":              {"team":"Houston Rockets",        "pos":"F","mpg":35,"usage":0.290,"ts":0.615,
                                  "roll5_pts":26.5,"roll5_reb":6.2,"roll5_ast":4.2,"roll5_threes":2.0},
    "Paolo Banchero":            {"team":"Orlando Magic",          "pos":"F","mpg":34,"usage":0.295,"ts":0.560,
                                  "roll5_pts":25.5,"roll5_reb":7.4,"roll5_ast":4.4,"roll5_threes":1.6},
}

OPP_DEF_POS = {t: {"G":114,"F":114,"C":114} for t in CURRENT_TEAM_STATS}
OPP_DEF_POS.update({
    "Oklahoma City Thunder": {"G":109,"F":110,"C":111},
    "Boston Celtics":        {"G":110,"F":110,"C":112},
    "Orlando Magic":         {"G":109,"F":109,"C":111},
    "Cleveland Cavaliers":   {"G":111,"F":111,"C":113},
    "Minnesota Timberwolves":{"G":110,"F":110,"C":112},
})


# ── Live player/profile + market loaders ───────────────────────────────────────

PLAYER_PROFILE_PATH = os.path.join(DATA_DIR, "player_profiles_latest.csv")
TEAM_PROFILE_PATH = os.path.join(DATA_DIR, "team_profiles_latest.csv")


def _boolish(value):
    return str(value).strip().lower() in {"1", "true", "yes", "y"}


def _float(value, default):
    try:
        v = float(value)
        return default if np.isnan(v) else v
    except Exception:
        return default


def load_team_profiles_into_context(path=TEAM_PROFILE_PATH):
    """Overlay seed fallbacks with real rolling team profiles from completed games."""
    global CURRENT_TEAM_STATS, TEAM_ROLLING
    if not os.path.exists(path):
        print("  [WARN] Real team profiles missing — seed fallback remains active")
        return 0
    try:
        df = pd.read_csv(path)
    except Exception as exc:
        print(f"  [WARN] Could not load team profiles: {exc}")
        return 0

    loaded = 0
    for _, r in df.iterrows():
        team = normalize_team(str(r.get("team", "")).strip())
        if team not in CURRENT_TEAM_STATS:
            continue
        CURRENT_TEAM_STATS[team] = {
            "net_rtg": _float(r.get("net_rtg"), CURRENT_TEAM_STATS[team].get("net_rtg", 0)),
            "ortg": _float(r.get("ortg"), CURRENT_TEAM_STATS[team].get("ortg", 114)),
            "drtg": _float(r.get("drtg"), CURRENT_TEAM_STATS[team].get("drtg", 114)),
            "pace": _float(r.get("pace"), CURRENT_TEAM_STATS[team].get("pace", 99)),
            "ts_pct": _float(r.get("ts_pct"), CURRENT_TEAM_STATS[team].get("ts_pct", 0.57)),
            "last_game_date": str(r.get("last_game_date", "")),
            "source": str(r.get("source", "COMPLETED_TEAM_BOX_SCORES")),
            **{key: _float(r.get(key), float("nan")) for key in BOX_METRICS},
        }
        TEAM_ROLLING[team] = {
            "roll5": _float(r.get("roll5_net_rtg"), CURRENT_TEAM_STATS[team]["net_rtg"]),
            "roll10": _float(r.get("roll10_net_rtg"), CURRENT_TEAM_STATS[team]["net_rtg"]),
            "roll_pts": _float(r.get("roll5_points"), CURRENT_TEAM_STATS[team]["ortg"]),
            "roll_allowed": _float(r.get("roll5_allowed"), CURRENT_TEAM_STATS[team]["drtg"]),
        }
        loaded += 1
    print(f"  Real team profiles loaded: {loaded} teams")
    return loaded


def load_player_profiles(path=PLAYER_PROFILE_PATH):
    """Load latest prior-game player/rotation profiles.

    Team assignment may be overridden by today's live prop feed so offseason trades
    do not force us to trust a stale final-game roster.
    """
    if not os.path.exists(path):
        return {}
    try:
        df = pd.read_csv(path)
    except Exception as exc:
        print(f"  [WARN] Could not load player profiles: {exc}")
        return {}

    profiles = {}
    for _, r in df.iterrows():
        player = str(r.get("player", "")).strip()
        if not player:
            continue
        profiles[player] = {
            "team": normalize_team(str(r.get("team", ""))),
            "pos": str(r.get("pos", "") or "").strip().upper() or "G",
            "mpg": _float(r.get("mpg"), 28.0),
            "roll5_minutes": _float(r.get("roll5_minutes"), None),
            "projected_minutes": _float(r.get("projected_minutes"), _float(r.get("mpg"), 28.0)),
            "usage": _float(r.get("usage"), 0.20),
            "ts": _float(r.get("ts"), 0.57),
            "roll5_pts": _float(r.get("roll5_pts"), 12.0),
            "roll5_reb": _float(r.get("roll5_reb"), 4.0),
            "roll5_ast": _float(r.get("roll5_ast"), 3.0),
            "roll5_threes": _float(r.get("roll5_threes"), 1.0),
            "roll5_pra": _float(r.get("roll5_pra"), 19.0),
            "rotation_stability_score": _float(r.get("rotation_stability_score"), 0.0),
            "rotation_risk_band": str(r.get("rotation_risk_band", "UNKNOWN")),
            "projected_role": str(r.get("projected_role", "UNKNOWN")),
            "last_game_date": str(r.get("last_game_date", "")),
            "profile_source": str(r.get("profile_source", "PRIOR_BOX_SCORES")),
        }
    return profiles


def load_posted_props(target_date, schedule=None):
    """Read scrape_props.py wide output and key lines by canonical matchup/player."""
    paths = [
        os.path.join("data/raw", f"props_wide_{target_date}.csv"),
        os.path.join("data/raw", "props_wide_today.csv"),
    ]
    path = next((p for p in paths if os.path.exists(p)), None)
    if not path:
        return {}
    try:
        df = pd.read_csv(path)
    except Exception as exc:
        print(f"  [WARN] Could not load posted props: {exc}")
        return {}
    if df.empty:
        return {}
    if "game_date" in df.columns:
        df = df[df["game_date"].astype(str).eq(str(target_date))].copy()
    if df.empty:
        return {}

    schedule = schedule or []
    out = {}
    stat_cols = {
        "posted_pts": "pts", "posted_reb": "reb", "posted_ast": "ast",
        "posted_threes": "threes", "posted_pra": "pra",
    }
    for _, r in df.iterrows():
        player = str(r.get("player", "")).strip()
        team = normalize_team(str(r.get("team", "")).strip())
        opp = normalize_team(str(r.get("opp_team", "")).strip())
        is_home = _boolish(r.get("is_home", False))

        home = team if is_home else opp
        away = opp if is_home else team
        if not home or not away or home == away:
            for g in schedule:
                gh, ga = g.get("home", ""), g.get("away", "")
                if team in {gh, ga}:
                    home, away = gh, ga
                    opp = ga if team == gh else gh
                    is_home = team == gh
                    break
        if not player or not home or not away:
            continue

        key = f"{away}@{home}"
        row = {
            "__team": team,
            "__opp": opp,
            "__is_home": bool(is_home),
            "__game_time": str(r.get("game_time", "")),
        }
        for col, stat in stat_cols.items():
            val = pd.to_numeric(pd.Series([r.get(col)]), errors="coerce").iloc[0]
            if pd.notna(val):
                row[stat] = float(val)
        if any(k in row for k in ("pts", "reb", "ast", "threes", "pra")):
            out.setdefault(key, {})[player] = row

    print(f"  Posted prop feed loaded: {sum(len(v) for v in out.values())} player-game rows")
    return out


def load_sportsbook_props(target_date, schedule=None):
    """Load FanDuel/DraftKings/Fanatics offers from The Odds API.

    Structure:
      matchup -> player -> {"__offers": {stat: [offer, ...]}}
    """
    paths = [
        os.path.join("data/raw", f"sportsbook_props_{target_date}.csv"),
        os.path.join("data/raw", "sportsbook_props_today.csv"),
    ]
    path = next((p for p in paths if os.path.exists(p)), None)
    if not path:
        return {}
    try:
        df = pd.read_csv(path)
    except Exception as exc:
        print(f"  [WARN] Could not load sportsbook props: {exc}")
        return {}
    if df.empty:
        return {}
    if "game_date" in df.columns:
        df = df[df["game_date"].astype(str).eq(str(target_date))].copy()
    if df.empty:
        return {}

    out = {}
    for _, r in df.iterrows():
        home = normalize_team(str(r.get("home_team", "")).strip())
        away = normalize_team(str(r.get("away_team", "")).strip())
        player = str(r.get("player", "")).strip()
        stat = str(r.get("stat", "")).strip().lower()
        side = str(r.get("side", "")).strip().upper()
        line = pd.to_numeric(pd.Series([r.get("line")]), errors="coerce").iloc[0]
        price = pd.to_numeric(pd.Series([r.get("price")]), errors="coerce").iloc[0]
        if not home or not away or not player or stat not in PROP_TARGETS:
            continue
        if side not in {"OVER","UNDER"} or pd.isna(line) or pd.isna(price):
            continue
        key = f"{away}@{home}"
        p = out.setdefault(key, {}).setdefault(player, {"__offers": {}})
        p["__offers"].setdefault(stat, []).append({
            "side": side,
            "line": float(line),
            "price": int(price),
            "book": str(r.get("book", "")),
            "book_key": str(r.get("book_key", "")),
            "no_vig_probability": _float(r.get("no_vig_probability"), None),
            "implied_probability": _float(r.get("implied_probability"), None),
            "last_update": str(r.get("last_update", "")),
            "source": str(r.get("source", "the-odds-api")),
        })

    print(
        f"  Sportsbook prop feed loaded: "
        f"{sum(len(v) for v in out.values())} player-game rows"
    )
    return out


def _american_decimal(price):
    p = _float(price, None)
    if p is None or p == 0:
        return None
    return 1.0 + (p / 100.0 if p > 0 else 100.0 / abs(p))


def _american_implied(price):
    dec = _american_decimal(price)
    return (1.0 / dec) if dec else None


def _normal_over_probability(pred, line, sigma):
    if sigma is None or sigma <= 0:
        return None
    z = (line - pred) / (sigma * math.sqrt(2.0))
    return 0.5 * (1.0 - math.erf(z))


def opposite_odds(offers, book_key, line, side):
    """The other side's price at the same book and line, so a fade of the model's side
    can be graded at a real quote."""
    other = "UNDER" if side == "OVER" else "OVER"
    for o in offers or []:
        if (o.get("book_key") == book_key and str(o.get("side", "")).upper() == other
                and _float(o.get("line"), None) == _float(line, None) and _float(o.get("price"), None)):
            return int(_float(o.get("price"), 0))
    return None


def novig_reference(offers, line, side):
    """Novig's quote on the same line and side as V1's selected sportsbook quote, for
    comparison only (never selected, never evidence)."""
    for o in offers or []:
        if (o.get("book_key") == "novig" and str(o.get("side", "")).upper() == side
                and _float(o.get("line"), None) == _float(line, None) and _float(o.get("price"), None)):
            return {"odds": int(_float(o.get("price"), 0)), "no_vig_probability": _float(o.get("no_vig_probability"), None)}
    return None


def _best_prop_offer(pred, model_info, offers, threshold):
    """Evaluate every book/line/side and return the highest-EV qualified offer."""
    if not offers:
        return None
    cv_mae = _float(model_info.get("cv_mae"), None)
    std_stat = _float(model_info.get("std_stat"), None)
    sigma_from_mae = cv_mae * math.sqrt(math.pi / 2.0) if cv_mae is not None else None
    sigma_candidates = [x for x in [sigma_from_mae, std_stat] if x is not None and x > 0]
    sigma = _float(model_info.get("residual_std"), None)
    if sigma is None or sigma <= 0:
        sigma = min(sigma_candidates) if sigma_candidates else max(0.75, threshold * 1.5)
    sigma = max(0.55, sigma)

    evaluated = []
    for offer in offers:
        line = _float(offer.get("line"), None)
        price = _float(offer.get("price"), None)
        side = str(offer.get("side", "")).upper()
        if line is None or price is None or side not in {"OVER","UNDER"}:
            continue
        p_over = _normal_over_probability(pred, line, sigma)
        if p_over is None:
            continue
        raw_model_p = p_over if side == "OVER" else 1.0 - p_over
        implied = _american_implied(price)
        market_p = _float(offer.get("no_vig_probability"), implied)
        dec = _american_decimal(price)
        if implied is None or market_p is None or dec is None:
            continue

        # The Normal-from-residual approximation is not trusted at face value: shrink
        # it toward the book's no-vig probability (fitted by calibrate_edges.py once
        # enough props are graded) and cap tails before EV/Kelly can act on it.
        model_p = prop_model_probability(raw_model_p, market_p)
        ev = model_p * dec - 1.0
        prob_edge = model_p - market_p
        directional_edge = pred - line if side == "OVER" else line - pred
        evaluated.append({
            **offer,
            "raw_model_probability": raw_model_p,
            "model_probability": model_p,
            "market_probability": market_p,
            "probability_edge": prob_edge,
            "ev": ev,
            "directional_edge": directional_edge,
            "sigma": sigma,
        })

    if not evaluated:
        return None

    # Line edge remains a guardrail; pricing can lower it to half the old threshold,
    # but probability edge + positive EV must independently confirm the play.
    min_line_edge = max(0.20, threshold * 0.50)
    qualified = [
        x for x in evaluated
        if x["directional_edge"] >= min_line_edge
        and x["probability_edge"] >= 0.020
        and x["ev"] >= 0.025
    ]
    pool = qualified if qualified else evaluated
    best = max(pool, key=lambda x: (x["ev"], x["probability_edge"], x["directional_edge"]))
    best["qualified"] = bool(best in qualified)
    best["offers_considered"] = len(evaluated)
    return best


def load_market_odds(target_date):
    """Load dated consensus display columns and the original executable quotes."""
    paths = [
        os.path.join("data/raw", f"odds_{target_date}.csv"),
        os.path.join("data/raw", "odds_today.csv"),
    ]
    path = next((p for p in paths if os.path.exists(p)), None)
    if not path:
        return {}
    try:
        df = pd.read_csv(path)
    except Exception as exc:
        print(f"  [WARN] Could not load market odds: {exc}")
        return {}
    if df.empty:
        return {}

    if "game_date" not in df.columns:
        return {}
    df = df[df["game_date"].astype(str).eq(str(target_date))]

    out = {}
    for _, r in df.iterrows():
        try:
            offers = json.loads(r.get("game_offers", "[]"))
            offers = offers if isinstance(offers, list) else []
        except (TypeError, ValueError):
            offers = []
        home = normalize_team(str(r.get("home_team", "")).strip())
        away = normalize_team(str(r.get("away_team", "")).strip())
        if not home or not away:
            continue
        out[f"{away}@{home}"] = {
            "game_offers": offers,
            "posted_spread": _float(r.get("spread_home"), None),
            "posted_total": _float(r.get("total"), None),
            "spread_home_juice": _float(r.get("spread_home_juice"), None),
            "total_over_juice": _float(r.get("total_over_juice"), None),
            "ml_home": _float(r.get("ml_home"), None),
            "ml_away": _float(r.get("ml_away"), None),
            "market_source": str(r.get("source", "the-odds-api")),
            "market_scraped_at": str(r.get("scraped_at", "")),
        }
    print(f"  Game market feed loaded: {len(out)} matchups")
    return out


def attach_market_odds(schedule, market_odds):
    for game in schedule:
        key = f"{game.get('away','')}@{game.get('home','')}"
        market = market_odds.get(key)
        if market:
            for k, v in market.items():
                if v is not None:
                    game[k] = v
    return schedule


def attach_schedule_fatigue(schedule, target_date, path="data/processed/master_all.csv"):
    """Attach true rest/B2B/3-in-4 context from all prior completed games."""
    if not schedule or not os.path.exists(path):
        return schedule
    try:
        hist = pd.read_csv(path)
    except Exception as exc:
        print(f"  [WARN] Could not load schedule history: {exc}")
        return schedule
    if hist.empty or "game_date" not in hist.columns:
        return schedule

    hist["game_date"] = pd.to_datetime(hist["game_date"], errors="coerce")
    hist = hist[hist["game_date"].notna()].copy()
    target_ts = pd.Timestamp(target_date)
    hist = hist[hist["game_date"] < target_ts].copy()

    season_start = target_date.year if target_date.month >= 7 else target_date.year - 1
    if "season" in hist.columns:
        season_vals = pd.to_numeric(hist["season"], errors="coerce")
        season_hist = hist[season_vals.eq(season_start)].copy()
        if not season_hist.empty:
            hist = season_hist

    team_dates = {}
    for _, r in hist.iterrows():
        gd = r["game_date"].normalize()
        for col in ("home_team","away_team"):
            team = normalize_team(str(r.get(col, "")).strip())
            if team:
                team_dates.setdefault(team, set()).add(gd)

    for game in schedule:
        for side in ("home","away"):
            team = game.get(side, "")
            dates = sorted(team_dates.get(team, set()))
            if dates:
                last = dates[-1]
                rest = max(0, min(7, int((target_ts - last).days - 1)))
                recent3 = sum(d >= target_ts - pd.Timedelta(days=3) for d in dates)
                game[f"{side}_rest"] = rest
                game[f"{side}_b2b"] = rest == 0
                game[f"{side}_3in4"] = recent3 >= 2
                game[f"{side}_game_num"] = len(dates) + 1
            else:
                game[f"{side}_rest"] = 2
                game[f"{side}_b2b"] = False
                game[f"{side}_3in4"] = False
                game[f"{side}_game_num"] = 1

        game["game_num"] = max(
            int(game.get("home_game_num", 1)),
            int(game.get("away_game_num", 1)),
        )
    return schedule


# ── Get today's schedule from ESPN ────────────────────────────────────────────

def fetch_todays_schedule(target_date: date) -> list:
    """Pull today's NBA games from ESPN public API."""
    import requests
    url = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
    params = {"dates": target_date.strftime("%Y%m%d"), "limit": 20}
    try:
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        print(f"  [WARN] Could not fetch schedule: {e}")
        return []

    games = []
    for event in data.get("events", []):
        comps = event.get("competitions", [{}])[0]
        competitors = comps.get("competitors", [])
        if len(competitors) < 2:
            continue
        home = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
        away = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])
        home_name = home.get("team", {}).get("displayName","")
        away_name = away.get("team", {}).get("displayName","")
        tip_time  = event.get("date","")

        odds_list = comps.get("odds",[{}])
        posted_total = odds_list[0].get("overUnder") if odds_list else None

        games.append({
            "home":         home_name,
            "away":         away_name,
            "tip":          tip_time,
            "posted_total": posted_total,
            "venue_context": venue_context(comps),
            "home_rest":    2,
            "away_rest":    2,
        })

    print(f"  Fetched {len(games)} games from ESPN for {target_date}")
    return games


# ── Loaders ───────────────────────────────────────────────────────────────────

def load_models(target_date=None):
    models = {}
    for key, fname in [("spread","spread_model.pkl"),
                        ("totals","totals_model.pkl"),
                        ("props", "props_models.pkl")]:
        path = os.path.join(MODEL_DIR, fname)
        if os.path.exists(path):
            try:
                with open(path,"rb") as f:
                    models[key] = pickle.load(f)
                print(f"  ✅ {fname} loaded")
            except Exception as exc:
                print(f"  [WARN] {fname} unreadable — skipping {key}: {exc}")
                models[key] = None
        else:
            print(f"  [WARN] {fname} not found — skipping {key} predictions")
            models[key] = None

    def verify_fresh(bundle, label, status_path, max_lag_days=14):
        if not bundle:
            return None
        if bundle.get("status") not in (None, "trained"):
            print(f"  [WARN] {label} bundle status={bundle.get('status')} — fail closed")
            return None
        if not os.path.exists(status_path):
            print(f"  [WARN] {label} freshness source missing — fail closed")
            return None
        try:
            status = json.load(open(status_path))
            feature_max = datetime.strptime(str(status.get("max_game_date")), "%Y-%m-%d").date()
            trained_raw = bundle.get("trained_through")
            trained = datetime.strptime(str(trained_raw), "%Y-%m-%d").date() if trained_raw else None
            if trained is None:
                print(f"  [WARN] {label} bundle has no trained_through stamp — fail closed")
                return None
            lag = (feature_max - trained).days
            print(f"  {label} training lag vs feature store: {lag} days")
            if lag > max_lag_days:
                print(
                    f"  [WARN] {label} model stale: trained through {trained}, "
                    f"features through {feature_max}. {label} bets disabled until retrain."
                )
                return None
            return bundle
        except Exception as exc:
            print(f"  [WARN] Could not verify {label} freshness: {exc}")
            return None

    team_status = os.path.join(DATA_DIR, "team_features_status.json")
    player_status = os.path.join(DATA_DIR, "player_features_status.json")
    models["spread"] = verify_fresh(models.get("spread"), "Spread", team_status)
    models["totals"] = verify_fresh(models.get("totals"), "Totals", team_status)
    models["props"] = verify_fresh(models.get("props"), "Props", player_status)
    return models.get("spread"), models.get("totals"), models.get("props")

def build_context(home, away, target_date, game):
    long_travel = (home in WEST and away in EAST) or (home in EAST and away in WEST)
    return {
        "home_rest_days":  game.get("home_rest", 2),
        "away_rest_days":  game.get("away_rest", 2),
        "home_b2b":        game.get("home_b2b", False),
        "away_b2b":        game.get("away_b2b", False),
        "home_3in4":       game.get("home_3in4", False),
        "away_3in4":       game.get("away_3in4", False),
        "long_travel":     long_travel,
        "east_to_west":    int(away in EAST and home in WEST),
        "west_to_east":    int(away in WEST and home in EAST),
        "season_game_num": game.get("game_num", 20),
        "home_game_num": game.get("home_game_num", game.get("game_num", 20)),
        "away_game_num": game.get("away_game_num", game.get("game_num", 20)),
        "month":           target_date.month,
    }


# ── Predictions ────────────────────────────────────────────────────────────────

def run_spread(home, away, ctx, bundle):
    if bundle is None:
        return None
    model = bundle["model"]
    feats = bundle["feature_names"]
    hs, as_ = CURRENT_TEAM_STATS.get(home,{}), CURRENT_TEAM_STATS.get(away,{})
    hr, ar  = TEAM_ROLLING.get(home,{}), TEAM_ROLLING.get(away,{})
    row = {f: 0 for f in feats}
    row.update({
        "home_rolling_5g":   hr.get("roll5",0),
        "away_rolling_5g":   ar.get("roll5",0),
        "rolling_diff_5g":   hr.get("roll5",0) - ar.get("roll5",0),
        "home_rolling_10g":  hr.get("roll10",0),
        "away_rolling_10g":  ar.get("roll10",0),
        "rolling_diff_10g":  hr.get("roll10",0) - ar.get("roll10",0),
        "home_net_rtg":      hs.get("net_rtg",0),
        "away_net_rtg":      as_.get("net_rtg",0),
        "net_rtg_diff":      hs.get("net_rtg",0) - as_.get("net_rtg",0),
        "home_ortg":         hs.get("ortg",114),
        "away_ortg":         as_.get("ortg",114),
        "home_drtg":         hs.get("drtg",114),
        "away_drtg":         as_.get("drtg",114),
        "home_pace":         hs.get("pace",99),
        "away_pace":         as_.get("pace",99),
        "avg_pace":          (hs.get("pace",99)+as_.get("pace",99))/2,
        "home_rest_days":    ctx["home_rest_days"],
        "away_rest_days":    ctx["away_rest_days"],
        "rest_diff":         ctx["home_rest_days"]-ctx["away_rest_days"],
        "home_back_to_back": int(ctx["home_b2b"]),
        "away_back_to_back": int(ctx["away_b2b"]),
        "home_three_in_four":int(ctx["home_3in4"]),
        "away_three_in_four":int(ctx["away_3in4"]),
        "long_travel":       int(ctx["long_travel"]),
        "east_to_west":      ctx["east_to_west"],
        "west_to_east":      ctx["west_to_east"],
        "season_game_num":   ctx["season_game_num"],
        "month":             ctx["month"],
        "is_playoff":        int(ctx["month"] in (4, 5, 6)),
        "home_vac_value":    ctx.get("home_vac_value", 0.0),
        "away_vac_value":    ctx.get("away_vac_value", 0.0),
        "vac_value_diff":    ctx.get("home_vac_value", 0.0) - ctx.get("away_vac_value", 0.0),
        "home_vac_minutes":  ctx.get("home_vac_minutes", 0.0),
        "away_vac_minutes":  ctx.get("away_vac_minutes", 0.0),
    })
    try:
        row.update(live_matchup_features(hs, as_, feats))
        X = pd.DataFrame([row])[feats]
        return round(float(model.predict(X)[0]), 1)
    except Exception as e:
        print(f"  [WARN] Spread prediction error: {e}")
        return None


def run_totals(home, away, ctx, bundle):
    if bundle is None:
        return None
    model = bundle["model"]
    feats = bundle["feature_names"]
    hs, as_ = CURRENT_TEAM_STATS.get(home,{}), CURRENT_TEAM_STATS.get(away,{})
    hr, ar  = TEAM_ROLLING.get(home,{}), TEAM_ROLLING.get(away,{})
    avg_p = (hs.get("pace",99)+as_.get("pace",99))/2
    row = {f: 0 for f in feats}
    row.update({
        "avg_pace": avg_p, "home_pace": hs.get("pace",99), "away_pace": as_.get("pace",99),
        "pace_sum": hs.get("pace",99)+as_.get("pace",99),
        "home_ortg": hs.get("ortg",114), "away_ortg": as_.get("ortg",114),
        "combined_ortg": hs.get("ortg",114)+as_.get("ortg",114),
        "home_drtg": hs.get("drtg",114), "away_drtg": as_.get("drtg",114),
        "combined_drtg": hs.get("drtg",114)+as_.get("drtg",114),
        "home_ts_pct": hs.get("ts_pct",0.575), "away_ts_pct": as_.get("ts_pct",0.575),
        "combined_ts": hs.get("ts_pct",0.575)+as_.get("ts_pct",0.575),
        "pace_x_ortg": avg_p*(hs.get("ortg",114)+as_.get("ortg",114))/200,
        "def_mismatch": abs((hs.get("ortg",114)-as_.get("drtg",114))-(as_.get("ortg",114)-hs.get("drtg",114))),
        "home_rolling_total_5g": hr.get("roll_pts",114),
        "away_rolling_total_5g": ar.get("roll_pts",114),
        "home_rolling_allowed_5g": hr.get("roll_allowed",114),
        "away_rolling_allowed_5g": ar.get("roll_allowed",114),
        "rolling_total_sum_5g": hr.get("roll_pts",114)+ar.get("roll_pts",114),
        "home_back_to_back": int(ctx["home_b2b"]),
        "away_back_to_back": int(ctx["away_b2b"]),
        "both_b2b": int(ctx["home_b2b"] and ctx["away_b2b"]),
        "home_rest_days": ctx["home_rest_days"], "away_rest_days": ctx["away_rest_days"],
        "long_travel": int(ctx["long_travel"]),
        "month": ctx["month"], "is_playoff": int(ctx["month"] in (4, 5, 6)),
        "season_game_num": ctx["season_game_num"],
        # Rotation regulars listed OUT (used once the retrained totals bundle has them).
        "home_vac_value": ctx.get("home_vac_value", 0.0), "away_vac_value": ctx.get("away_vac_value", 0.0),
        "home_vac_minutes": ctx.get("home_vac_minutes", 0.0), "away_vac_minutes": ctx.get("away_vac_minutes", 0.0),
        "vac_value_sum": ctx.get("home_vac_value", 0.0) + ctx.get("away_vac_value", 0.0),
        "vac_minutes_sum": ctx.get("home_vac_minutes", 0.0) + ctx.get("away_vac_minutes", 0.0),
    })
    try:
        row.update(live_matchup_features(hs, as_, feats))
        X = pd.DataFrame([row])[feats]
        pred = round(float(model.predict(X)[0]), 1)
        if not (180.0 <= pred <= 280.0):
            print(f"  [WARN] Totals prediction failed sanity gate: {pred}")
            return None
        return pred
    except Exception as e:
        print(f"  [WARN] Totals prediction error: {e}")
        return None


def run_props(home, away, ctx, bundle, posted_lines=None, opportunity_adjustments=None, availability_ready=True,
              neutral_shadow=False):
    if bundle is None:
        return []
    models = bundle.get("models", {})
    thresholds = bundle.get("thresholds", {})
    if not models:
        return []

    posted = posted_lines or {}
    opportunity_adjustments = opportunity_adjustments or {}
    profiles = load_player_profiles()
    player_pool = dict(PLAYER_PROPS)
    player_pool.update(profiles)

    # A live market defines the actionable player universe. Without a market feed
    # we may still publish projections, but no bet signal is generated.
    candidates = list(posted.keys()) if posted else [
        p for p, pdata in player_pool.items() if pdata.get("team") in [home, away]
    ]

    results = []
    avg_pace = (
        CURRENT_TEAM_STATS.get(home, {}).get("pace", 99)
        + CURRENT_TEAM_STATS.get(away, {}).get("pace", 99)
    ) / 2

    for player in candidates:
        pdata = player_pool.get(player)
        if not pdata:
            continue
        pdata = dict(pdata)
        live = posted.get(player, {})
        live_team = normalize_team(str(live.get("__team", "")))
        if live_team in [home, away]:
            pdata["team"] = live_team
        if pdata.get("team") not in [home, away]:
            continue

        opp = away if pdata["team"] == home else home
        pos = str(pdata.get("pos", "G") or "G").upper()
        opp_def = CURRENT_TEAM_STATS.get(opp, {}).get("drtg", 114)
        is_home = int(pdata["team"] == home)
        b2b = ctx["home_b2b"] if is_home else ctx["away_b2b"]
        rest = ctx["home_rest_days"] if is_home else ctx["away_rest_days"]

        base_min = _float(pdata.get("projected_minutes"), _float(pdata.get("mpg"), 28.0))
        proj_min = base_min
        usage = _float(pdata.get("usage"), 0.20)
        roll5_pts = _float(pdata.get("roll5_pts"), 18.0)
        roll5_reb = _float(pdata.get("roll5_reb"), 6.0)
        roll5_ast = _float(pdata.get("roll5_ast"), 4.0)
        roll5_threes = _float(pdata.get("roll5_threes"), 1.0)
        roll5_pra = _float(pdata.get("roll5_pra"), roll5_pts + roll5_reb + roll5_ast)

        opp_adj = opportunity_adjustments.get(player)
        injury_status = "ACTIVE_OR_UNKNOWN"
        opportunity_direction = "UNCHANGED"
        if opp_adj:
            # Adjust forward-looking minutes/usage only. Rolling box-score features
            # remain historical evidence; scaling them too would double-count the vacancy.
            proj_min = _float(opp_adj.get("adjusted_minutes"), proj_min)
            usage = _float(opp_adj.get("adjusted_usage"), usage)
            sev = str(opp_adj.get("injury_severity") or "").upper()
            delta = _float(opp_adj.get("minutes_delta"), 0.0)
            if sev:
                injury_status = sev
            elif delta > 0:
                injury_status = "OPPORTUNITY_UP"
            opportunity_direction = "UP" if delta > 0.05 else ("DOWN" if delta < -0.05 else "UNCHANGED")

        # Schedule fatigue is applied after injury/opportunity redistribution.
        proj_min *= (0.95 if b2b else 1.0)
        if proj_min <= 0:
            continue

        # Large unexplained differences from recently played minutes are risky.
        # Preserve the raw forecast for research but block an unreliable prop.
        recent_minutes = _float(pdata.get("roll5_minutes"), None)
        minutes_gap = (round(proj_min - recent_minutes, 2)
                       if recent_minutes is not None else None)
        verified_vacancy_gain = _float(opp_adj.get("minutes_delta"), 0.0) if opp_adj else 0.0
        minutes_guard = (minutes_gap is not None and abs(minutes_gap) > 8.0
                         and verified_vacancy_gain < 2.0)
        shadow_minutes = (round(.65 * proj_min + .35 * recent_minutes, 1)
                          if recent_minutes is not None else None)

        ts = _float(pdata.get("ts"), 0.57)
        row = {
            "minutes": proj_min,
            "roll5_minutes": _float(pdata.get("mpg"), base_min),
            "usage": usage,
            "ts_pct": ts,
            "opp_drtg_pos": opp_def,
            "avg_pace": avg_pace,
            "team_pace": CURRENT_TEAM_STATS.get(pdata["team"], {}).get("pace", 99),
            "rest_days": rest,
            "is_home": is_home,
            "roll5_pts": roll5_pts,
            "roll5_reb": roll5_reb,
            "roll5_ast": roll5_ast,
            "roll5_threes": roll5_threes,
            "roll5_pra": roll5_pra,
            "season_game_num": ctx["season_game_num"],
            "month": ctx["month"],
            "def_adj": 114 - opp_def,
            "usage_pace": usage * avg_pace / 99.0,
        }

        if bundle.get("feature_semantics_version") == PROP_FEATURE_VERSION:
            if pdata.get("roll5_minutes") is None:
                continue
            row["roll5_minutes"] = pdata["roll5_minutes"]
            row["roll10_minutes"] = pdata.get("mpg", base_min)
            row["season_game_num"] = ctx["home_game_num"] if is_home else ctx["away_game_num"]
            # proj_min above already includes fatigue; the shared builder applies it once.
            row = build_prop_features(row, projected_minutes=proj_min / (0.95 if b2b else 1.0), projected_usage=usage)

        player_result = {
            "player": player,
            "team": pdata["team"],
            "opp": opp,
            "pos": pos,
            "opponent_defense_scope": "TEAM_OVERALL",
            "proj_min": round(proj_min, 1),
            "base_proj_min": round(base_min, 1),
            "recent_minutes": recent_minutes,
            "minutes_gap": minutes_gap,
            "minutes_guard": minutes_guard,
            "shadow_stabilized_minutes": shadow_minutes,
            "b2b": bool(b2b),
            "injury_status": injury_status,
            "opportunity_direction": opportunity_direction,
            "opportunity_minutes_delta": (
                round(_float(opp_adj.get("minutes_delta"), 0.0), 2) if opp_adj else 0.0
            ),
            "vacancy_sources": opp_adj.get("vacancy_sources", "") if opp_adj else "",
            "rotation_stability_score": pdata.get("rotation_stability_score"),
            "rotation_risk_band": pdata.get("rotation_risk_band", "UNKNOWN"),
            "projected_role": pdata.get("projected_role", "UNKNOWN"),
            "profile_source": pdata.get("profile_source", "SEED_FALLBACK"),
            "props": {},
        }

        offers_by_stat = live.get("__offers", {})
        for target in PROP_TARGETS:
            if target not in models:
                continue
            m = models[target]
            feats = [f for f in m["features"] if f in row]
            try:
                X = pd.DataFrame([row])[feats]
                pred = float(m["model"].predict(X)[0])
            except Exception as exc:
                print(f"  [WARN] {player} {target} prediction failed: {exc}")
                continue

            neutral_projection = None
            if neutral_shadow:
                try:
                    neutral_projection = prop_sensitivity(
                        row, feats, lambda features: m["model"].predict(pd.DataFrame([features])[feats])[0])
                except Exception as exc:
                    print(f"  [WARN] {player} {target} neutral shadow unavailable: {exc}")

            thresh = thresholds.get(target, 2.0)
            v2_pred = v2_shadow_prediction(player, target, row)
            offers = offers_by_stat.get(target, [])
            # V1 selects among FanDuel, DraftKings and Fanatics only; Novig is a reference.
            book_offers = [o for o in offers if o.get("book_key") in V1_BOOKS]
            best = _best_prop_offer(pred, m, book_offers, thresh) if book_offers else None

            if best:
                side = best["side"]
                signed_edge = pred - best["line"]
                availability_block = (
                    not availability_ready or injury_status in {"OUT", "DOUBTFUL", "QUESTIONABLE"}
                    or minutes_guard
                )
                block_reason = (
                    "UNVERIFIED_INJURY_FEED" if not availability_ready else
                    "PLAYER_AVAILABILITY" if injury_status in {"OUT", "DOUBTFUL", "QUESTIONABLE"} else
                    "UNSTABLE_MINUTES" if minutes_guard else None
                )
                player_result["props"][target] = {
                    "pred": round(pred, 2),
                    "line": best["line"],
                    "edge": round(signed_edge, 2),
                    "signal": side if best["qualified"] and not availability_block else None,
                    "offer_side": side,
                    "availability_block": availability_block,
                    "block_reason": block_reason,
                    "book": best.get("book"),
                    "book_key": best.get("book_key"),
                    "odds": int(best["price"]),
                    "raw_model_probability": round(best["raw_model_probability"], 4),
                    "model_probability": round(best["model_probability"], 4),
                    "market_probability": round(best["market_probability"], 4),
                    "probability_calibration": PROP_CALIBRATION_LABEL,
                    "probability_edge": round(best["probability_edge"], 4),
                    "ev": round(best["ev"], 4),
                    "sigma": round(best["sigma"], 4),
                    "offers_considered": best["offers_considered"],
                    "market_source": best.get("source", "the-odds-api"),
                    "v2_pred": v2_pred,
                    "novig_reference": novig_reference(offers, best["line"], side),
                    "opposite_odds": opposite_odds(book_offers, best.get("book_key"), best["line"], side),
                }
                if neutral_projection is not None:
                    player_result["props"][target]["neutral_court_shadow"] = neutral_projection
                continue

            # PrizePicks / single-line fallback: projection-only edge, no priced EV.
            line = live.get(target)
            edge = round(pred - line, 2) if line is not None else None
            signal = None
            if edge is not None:
                if edge > thresh:
                    signal = "OVER"
                elif edge < -thresh:
                    signal = "UNDER"
            availability_block = (
                not availability_ready or injury_status in {"OUT", "DOUBTFUL", "QUESTIONABLE"}
                or minutes_guard
            )
            if availability_block:
                signal = None
            block_reason = (
                "UNVERIFIED_INJURY_FEED" if not availability_ready else
                "PLAYER_AVAILABILITY" if injury_status in {"OUT", "DOUBTFUL", "QUESTIONABLE"} else
                "UNSTABLE_MINUTES" if minutes_guard else None
            )
            player_result["props"][target] = {
                "pred": round(pred, 2), "line": line, "edge": edge, "signal": signal,
                "availability_block": availability_block,
                "block_reason": block_reason,
                "book": None, "book_key": None, "odds": None,
                "model_probability": None, "market_probability": None,
                "probability_edge": None, "ev": None,
                "offers_considered": 0,
                "market_source": "prizepicks" if line is not None else None,
                "v2_pred": v2_pred,
            }
            if neutral_projection is not None:
                player_result["props"][target]["neutral_court_shadow"] = neutral_projection

        if player_result["props"]:
            results.append(player_result)
    return results

def score_confidence(edge, model_type):
    t = {"spread":{"HIGH":5.0,"MED":3.0},"totals":{"HIGH":5.0,"MED":2.5},"props":{"HIGH":3.5,"MED":2.0}}.get(model_type,{"HIGH":5,"MED":3})
    ae = abs(edge) if edge else 0
    if ae >= t["HIGH"]: return "HIGH", 3
    if ae >= t["MED"]:  return "MED",  2
    return "LOW", 1


# Data-collection bets (user decision 2026-11-17): every day V1 also issues its
# DATA_BETS_PER_DAY strongest prop opinions as flat 1-unit BETs, whatever the
# qualification rules say, so the forward record measures the model directly (follow
# or fade). Strength = raw model probability minus the quote's no-vig probability.
# Players with an availability block are skipped; one prop per player.
DATA_BETS_PER_DAY = 10
DATA_BET_UNITS = 1.0
DATA_BET_POLICY = "DATA_COLLECTION_TOP10_RAW_EDGE"


def data_collection_bets(games_output, existing, n=DATA_BETS_PER_DAY):
    taken = {str(b.get("player", "")).strip().lower() for b in existing if b.get("type") == "PROP"}
    pool = []
    for g in games_output:
        matchup = f"{g['away']['name']} @ {g['home']['name']}"
        for pr in g.get("props", []):
            for pt, pd_data in pr["props"].items():
                side = pd_data.get("offer_side")
                raw, mkt = _float(pd_data.get("raw_model_probability"), None), _float(pd_data.get("market_probability"), None)
                if (pd_data.get("availability_block") or side not in {"OVER", "UNDER"} or raw is None or mkt is None
                        or pd_data.get("book_key") not in V1_BOOKS or pd_data.get("odds") is None):
                    continue
                pool.append((raw - mkt, g, matchup, pr, pt, pd_data))
    pool.sort(key=lambda x: -x[0])
    picks = []
    for strength, g, matchup, pr, pt, pd_data in pool:
        key = str(pr["player"]).strip().lower()
        if key in taken:
            continue
        taken.add(key)
        side = pd_data["offer_side"]
        pd_data["signal"] = side                 # the dashboard and ledger treat it as a BET
        pd_data["bet_tier"] = "DATA_COLLECTION"
        picks.append({
            "type": "PROP", "game": matchup,
            "play": f"{pr['player']} {pt.upper()} {side} {pd_data['line']}",
            "market_line": pd_data.get("line"), "market_odds": pd_data.get("odds"),
            "market_source": pd_data.get("market_source"), "book": pd_data.get("book"),
            "book_key": pd_data.get("book_key"), "model_projection": pd_data.get("pred"),
            "model_probability": pd_data.get("model_probability"),
            "raw_model_probability": pd_data.get("raw_model_probability"),
            "market_probability": pd_data.get("market_probability"),
            "probability_edge": pd_data.get("probability_edge"), "ev": pd_data.get("ev"),
            "player": pr["player"], "stat": pt.upper(), "side": side, "edge": pd_data.get("edge"),
            "conf": "DATA", "stars": 1, "tip": g["tip"],
            "units": DATA_BET_UNITS, "dollar_amt": DATA_BET_UNITS * 10.0, "verdict": "BET",
            "bet_tier": "DATA_COLLECTION", "bet_policy": DATA_BET_POLICY,
            "raw_edge_vs_market": round(strength, 4), "opposite_odds": pd_data.get("opposite_odds"),
        })
        if len(picks) >= n:
            break
    return picks


def collect_best_bets(games_output):
    candidates = []
    for g in games_output:
        home, away = g["home"]["name"], g["away"]["name"]
        matchup = f"{away} @ {home}"
        sp = g["spread"]
        if sp.get("edge") is not None and sp.get("selected_quote"):
            quote = sp["selected_quote"]
            conf, stars = score_confidence(sp["edge"], "spread")
            if stars >= 2:
                candidates.append({
                    "type":"SPREAD","game":matchup,"play":sp.get("play") or sp["model_line"],
                    "market_line":quote["line"],"market_odds":quote["price"],
                    "book":quote["book"],"book_key":quote["book_key"],"side":quote["side"],
                    "quote_policy":quote["quote_policy"],"model_probability":quote["model_probability"],
                    "market_probability":quote.get("no_vig_probability"),"ev":quote["ev"],
                    "market_source":sp.get("source"),"model_projection":sp.get("pred"),
                    "edge":sp["edge"],"conf":conf,"stars":stars,"tip":g["tip"]
                })
        tot = g["totals"]
        if tot.get("edge") is not None and tot.get("selected_quote"):
            quote = tot["selected_quote"]
            conf, stars = score_confidence(tot["edge"], "totals")
            if stars >= 2:
                candidates.append({
                    "type":"TOTAL","game":matchup,
                    "play":f"{tot['play']} {tot['line']}",
                    "market_line":quote["line"],"market_odds":quote["price"],
                    "book":quote["book"],"book_key":quote["book_key"],"side":quote["side"],
                    "quote_policy":quote["quote_policy"],"model_probability":quote["model_probability"],
                    "market_probability":quote.get("no_vig_probability"),"ev":quote["ev"],
                    "market_source":tot.get("source"),"model_projection":tot.get("pred"),
                    "edge":tot["edge"],"conf":conf,"stars":stars,"tip":g["tip"]
                })
        for pr in g.get("props",[]):
            for pt, pd_data in pr["props"].items():
                if pd_data["signal"] and pd_data["edge"] is not None:
                    conf, stars = score_confidence(pd_data["edge"], "props")
                    ev = _float(pd_data.get("ev"), None)
                    p_edge = _float(pd_data.get("probability_edge"), None)
                    if ev is not None:
                        if ev >= 0.08 and (p_edge or 0) >= 0.04:
                            conf, stars = "HIGH", max(stars, 3)
                        elif ev >= 0.04 and (p_edge or 0) >= 0.025:
                            conf, stars = "MED", max(stars, 2)
                    if stars >= 2:
                        candidates.append({
                            "type":"PROP","game":matchup,
                            "play":f"{pr['player']} {pt.upper()} {pd_data['signal']} {pd_data['line']}",
                            "market_line":pd_data.get("line"),"market_odds":pd_data.get("odds"),
                            "market_source":pd_data.get("market_source"),"book":pd_data.get("book"),
                            "book_key":pd_data.get("book_key"),"model_projection":pd_data.get("pred"),
                            "model_probability":pd_data.get("model_probability"),
                            "market_probability":pd_data.get("market_probability"),
                            "probability_edge":pd_data.get("probability_edge"),"ev":pd_data.get("ev"),
                            "player":pr["player"],"stat":pt.upper(),"side":pd_data.get("signal"),
                            "edge":pd_data["edge"],"conf":conf,"stars":stars,"tip":g["tip"],
                            "proj_min":pr.get("proj_min"),"opportunity_direction":pr.get("opportunity_direction"),
                            "vacancy_sources":pr.get("vacancy_sources"),
                        })

    def ranking_score(b):
        # Stars remain primary. Among equally-rated props, use priced EV and
        # probability edge before raw stat-unit edge so cross-stat magnitudes
        # (e.g. PRA vs threes) are not treated as directly comparable.
        return (
            -int(b.get("stars",0)),
            -float(b.get("ev") or -999 if b.get("type")=="PROP" else 0),
            -float(b.get("probability_edge") or 0),
            -abs(float(b.get("edge") or 0)),
        )

    candidates.sort(key=ranking_score)

    # Portfolio guard: same-player prop bets share minutes/usage/game-state risk.
    # Preserve all candidate signals in game output, but allow only one final
    # bankroll-bearing prop per player.
    selected = []
    prop_players = set()
    for bet in candidates:
        if bet.get("type") == "PROP":
            key = str(bet.get("player","")).strip().lower()
            if key in prop_players:
                continue
            prop_players.add(key)
            bet["portfolio_guard"] = "ONE_PROP_PER_PLAYER"
        selected.append(bet)
        if len(selected) >= 8:
            break

    for i, b in enumerate(selected):
        b["rank"] = i + 1
    return selected


def run_pipeline(target_date: date, schedule: list, posted_props: dict = None, *, neutral_shadow=False):
    print(f"\n═══ NBA DAILY PIPELINE — {target_date} ═══\n")
    load_team_profiles_into_context()
    spread_bundle, totals_bundle, props_bundle = load_models(target_date)
    load_v2_shadow(target_date)

    # Fail closed when the injury feed is stale, failed or belongs to another
    # date. Research projections may publish; none are eligible as prop bets.
    injury_health = assess_injury_feed(target_date)
    if not injury_health["healthy"]:
        print(f"  [WARN] Injury feed unverified: {injury_health['reason']} — props research-only")

    # Build transparent injury-driven minutes/usage opportunity adjustments.
    opportunity_adjustments = {}
    inj_df = pd.DataFrame()
    injuries_path = "data/raw/injuries_today.csv"
    if os.path.exists(injuries_path):
        try:
            inj_df = pd.read_csv(injuries_path)
            out_count = int(inj_df["is_out"].sum()) if "is_out" in inj_df.columns and not inj_df.empty else 0
            print(f"  Injuries loaded: {out_count} OUT/DOUBTFUL flags")
        except Exception:
            inj_df = pd.DataFrame()
    # Rotation regulars listed OUT, measured exactly as the spread model's training
    # absences (team_availability.py). An unverified injury feed counts nobody out.
    slate_teams = {t for g in schedule for t in (g.get("home"), g.get("away")) if t}
    try:
        availability = team_availability.live_availability(
            team_availability.load_player_logs(),
            inj_df if injury_health["healthy"] else pd.DataFrame(), slate_teams)
        missing = {t: v["players"] for t, v in availability.items() if v["players"]}
        print(f"  Rotation absences (OUT): {sum(len(v) for v in missing.values())} players on {len(missing)} teams")
    except Exception as exc:
        print(f"  [WARN] Team availability failed: {exc}")
        availability = {}

    # Each team's first-quarter record this season (display context; see
    # quarter_records.py for why it is not a spread-model feature).
    try:
        q1_records = quarter_records.live_q1_records(
            quarter_records.load_q1_games(), slate_teams, nba_season_start_year(target_date))
    except Exception as exc:
        print(f"  [WARN] First-quarter records failed: {exc}")
        q1_records = {}

    if OPPORTUNITY_AVAILABLE and injury_health["healthy"]:
        try:
            opportunity_adjustments = build_opportunity_adjustments(str(target_date))
            print(f"  Opportunity adjustments: {len(opportunity_adjustments)} players")
        except Exception as exc:
            print(f"  [WARN] Opportunity redistribution failed: {exc}")

    # Load referee stats
    ref_stats_df = None
    ref_path = "data/raw/ref_stats.csv"
    if REFS_AVAILABLE and os.path.exists(ref_path):
        ref_stats_df = pd.read_csv(ref_path)
        print(f"  Ref stats loaded: {len(ref_stats_df)} officials")

    # Load today's ref assignments
    ref_assignments = {}
    ref_assign_path = "data/raw/ref_assignments_today.csv"
    if os.path.exists(ref_assign_path):
        ra = pd.read_csv(ref_assign_path)
        if "refs" in ra.columns and "home_team" in ra.columns:
            for _, row in ra.iterrows():
                key = f"{row.get('away_team','')}@{row.get('home_team','')}"
                ref_assignments[key] = str(row.get("refs",""))

    posted_props  = posted_props or {}
    games_output  = []

    if not schedule:
        print("  No games scheduled today.")

    for game in schedule:
        home = game.get("home","")
        away = game.get("away","")
        tip  = game.get("tip","TBD")
        if not home or not away:
            continue

        print(f"  Processing: {away} @ {home}")
        ctx = build_context(home, away, target_date, game)
        for side, team in (("home", home), ("away", away)):
            a = availability.get(team, {})
            ctx[f"{side}_vac_value"] = a.get("vac_value", 0.0)
            ctx[f"{side}_vac_minutes"] = a.get("vac_minutes", 0.0)
            ctx[f"{side}_out"] = a.get("players", [])

        # Add referee crew stats to context
        game_key_ref = f"{away}@{home}"
        refs_str = ref_assignments.get(game_key_ref, "")
        if refs_str and ref_stats_df is not None and REFS_AVAILABLE:
            crew = get_crew_stats(refs_str, ref_stats_df)
            ctx.update({
                "crew_avg_total": crew.get("crew_avg_total", 224.0),
                "crew_total_adj": crew.get("crew_total_adj", 0.0),
                "crew_over_rate": crew.get("crew_over_rate", 0.5),
                "crew_foul_rate": crew.get("crew_foul_rate", 42.0),
                "crew_refs":      refs_str,
            })

        spread_pred = run_spread(home, away, ctx, spread_bundle)
        posted_spread = game.get("posted_spread")
        spread_edge = (
            round(spread_pred - (-posted_spread), 1)
            if spread_pred is not None and posted_spread is not None else None
        )
        spread_conf, spread_stars = score_confidence(spread_edge or 0, "spread")
        spread_play = None
        if posted_spread is not None and spread_edge is not None:
            if spread_edge > 0:
                spread_play = f"{home} {posted_spread:+.1f}"
            elif spread_edge < 0:
                spread_play = f"{away} {-posted_spread:+.1f}"

        total_pred = run_totals(home, away, ctx, totals_bundle)
        posted_total = game.get("posted_total")
        total_edge = (
            round(total_pred-posted_total,1)
            if total_pred is not None and posted_total is not None else None
        )
        total_play = ("OVER" if total_edge > 0 else "UNDER") if total_edge is not None else None
        total_conf, total_stars = score_confidence(total_edge or 0, "totals")

        spread_quote = select_offer(spread_pred, "SPREAD", game.get("game_offers", []))
        total_quote = select_offer(total_pred, "TOTAL", game.get("game_offers", []))
        spread_reference = spread_quote or select_offer(spread_pred, "SPREAD", game.get("game_offers", []), require_value=False)
        total_reference = total_quote or select_offer(total_pred, "TOTAL", game.get("game_offers", []), require_value=False)
        if spread_quote:
            posted_spread = spread_quote["line"] * (1 if spread_quote["side"] == "HOME" else -1)
            spread_edge = spread_quote["edge"] * (1 if spread_quote["side"] == "HOME" else -1)
            selected_team = home if spread_quote["side"] == "HOME" else away
            spread_play = f"{selected_team} {spread_quote['line']:+g}"
            spread_conf, spread_stars = score_confidence(spread_edge, "spread")
        else:
            spread_play, spread_conf, spread_stars = None, "LOW", 1
        if total_quote:
            posted_total = total_quote["line"]
            total_play = total_quote["side"]
            total_edge = total_quote["edge"] * (1 if total_play == "OVER" else -1)
            total_conf, total_stars = score_confidence(total_edge, "totals")
        else:
            total_play, total_conf, total_stars = None, "LOW", 1

        site = game.get("venue_context") or venue_context({})
        compare_neutral = neutral_shadow and confirmed_neutral(site)
        props_out = run_props(
            home, away, ctx, props_bundle,
            posted_props.get(f"{away}@{home}", {}),
            opportunity_adjustments=opportunity_adjustments,
            availability_ready=injury_health["healthy"],
            neutral_shadow=compare_neutral,
        )
        neutral_game = None
        if compare_neutral:
            try:
                neutral_game = game_sensitivity(home, away, ctx, site,
                    lambda h, a, c: run_spread(h, a, c, spread_bundle),
                    lambda h, a, c: run_totals(h, a, c, totals_bundle))
            except Exception as exc:
                print(f"  [WARN] Neutral game sensitivity unavailable: {exc}")

        flags = []
        if ctx["away_b2b"]:    flags.append(f"B2B ({TEAM_ABBR.get(away, away[:3].upper())})")
        if ctx["home_b2b"]:    flags.append(f"B2B ({TEAM_ABBR.get(home, home[:3].upper())})")
        if ctx["long_travel"]: flags.append("Travel")

        def fmt_line(pred, h, a):
            if pred is None:
                return None
            if abs(pred) < 0.5:
                return "Pick'em"
            return f"{h} -{abs(pred):.1f}" if pred > 0 else f"{a} -{abs(pred):.1f}"

        hs  = CURRENT_TEAM_STATS.get(home,{})
        as_ = CURRENT_TEAM_STATS.get(away,{})

        games_output.append({
            "tip": tip,
            "venue_context": site,
            "event_id": game.get("event_id") or game.get("game_id"),
            "minutes_to_tip": game.get("minutes_to_tip"),
            "home": {"name":home,"abbr":TEAM_ABBR.get(home, home[:3].upper()),"record":game.get("home_record","?-?"),"net_rtg":hs.get("net_rtg",0),
                     "q1":q1_records.get(home)},
            "away": {"name":away,"abbr":TEAM_ABBR.get(away, away[:3].upper()),"record":game.get("away_record","?-?"),"net_rtg":as_.get("net_rtg",0),
                     "q1":q1_records.get(away)},
            "spread": {"pred":spread_pred,"model_line":fmt_line(spread_pred,home,away),
                       "shadow_anchored_margin": round(.35 * spread_pred + .65 * (-posted_spread), 1) if spread_pred is not None and posted_spread is not None else None,
                       "shadow_policy": "RESEARCH_ONLY_35_MODEL_65_MARKET",
                       "posted_line":posted_spread,"edge":spread_edge,"play":spread_play,
                       "juice":spread_quote["price"] if spread_quote else None,
                       "source":"the-odds-api-exact-book" if spread_quote else game.get("market_source"),
                       "selected_quote":spread_quote,
                       "reference_quote":spread_reference,
                       "conf":spread_conf,"stars":spread_stars},
            "totals": {"pred":total_pred,"line":posted_total,"edge":total_edge,
                       "play":total_play,"juice":total_quote["price"] if total_quote else None,
                       "source":"the-odds-api-exact-book" if total_quote else game.get("market_source"),
                       "selected_quote":total_quote,
                       "reference_quote":total_reference,
                       "conf":total_conf,"stars":total_stars},
            "props": props_out, "flags": flags,
            "ctx": {k:v for k,v in ctx.items() if not isinstance(v, np.bool_)},
        })
        if neutral_game is not None:
            games_output[-1]["neutral_court_shadow"] = neutral_game

    best_bets = collect_best_bets(games_output)

    # Apply Kelly sizing to best bets
    if KELLY_AVAILABLE and best_bets:
        best_bets = size_all_bets(best_bets, bankroll=1000.0)
        print(f"  Kelly sizing applied: {sum(1 for b in best_bets if b.get('units',0)>0)} bets sized")
    for b in best_bets:
        b.setdefault("bet_tier", "QUALIFIED")
    data_bets = data_collection_bets(games_output, [b for b in best_bets if str(b.get("verdict", "BET")).upper() in {"BET", "STRONG"}])
    best_bets = best_bets + data_bets
    for i, b in enumerate(best_bets):
        b["rank"] = i + 1
    print(f"  Data-collection bets: {len(data_bets)} (flat {DATA_BET_UNITS}u, {DATA_BET_POLICY})")

    return {
        "date":       str(target_date),
        "generated":  datetime.now().astimezone().isoformat(),
        "model_version": "NBA_V1.0",
        "model_artifacts": {name: artifact_id(os.path.join(MODEL_DIR, filename)) for name, filename in
                            (("SPREAD", "spread_model.pkl"), ("TOTAL", "totals_model.pkl"), ("PROP", "props_models.pkl"))},
        "model_families": {name: model_family_id(os.path.join(MODEL_DIR, filename)) for name, filename in
                           (("SPREAD", "spread_model.pkl"), ("TOTAL", "totals_model.pkl"), ("PROP", "props_models.pkl"))},
        "calibration_id": artifact_id(os.path.join(MODEL_DIR, "edge_calibration.json")),
        "model_state": "RESEARCH_FORWARD_TESTING",
        "research_only": True,
        "production_ready": False,
        "portfolio_policy": "ONE_FINAL_PROP_PER_PLAYER",
        "injury_feed": injury_health,
        "qualification_audit": summarize_qualification(games_output, best_bets),
        "games":      games_output,
        "best_bets":  best_bets,
        "model_stats":{"spread":{"algo":"Ridge / GBR","cv_mae":None,"dir_acc":None,"strong_ats":None,"n":0},
                       "totals":{"algo":"Ridge / RF","cv_mae":None,"ou_acc":None,"strong_ou":None,"n":0},
                       "props": {"algo":"Ridge / HistGBR","cv_mae":None,"hit_rate":None,"strong_hr":None,"n":0}},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=str(date.today()))
    parser.add_argument("--out",  default=None)
    parser.add_argument("--min-minutes-to-tip", type=float, default=None)
    parser.add_argument("--max-minutes-to-tip", type=float, default=None)
    args = parser.parse_args()

    target   = datetime.strptime(args.date, "%Y-%m-%d").date()
    schedule = fetch_todays_schedule(target)
    now_utc = datetime.now(timezone.utc)
    pre_tip = []
    for game in schedule:
        tip = str(game.get("tip", "") or "")
        try:
            tip_dt = datetime.fromisoformat(tip.replace("Z", "+00:00")).astimezone(timezone.utc)
            minutes_to_tip = (tip_dt - now_utc).total_seconds() / 60.0
        except Exception:
            tip_dt = None
            minutes_to_tip = None
        if tip_dt is not None and minutes_to_tip <= 0:
            continue
        if (
            args.min_minutes_to_tip is not None
            and minutes_to_tip is not None
            and minutes_to_tip < args.min_minutes_to_tip
        ):
            continue
        if (
            args.max_minutes_to_tip is not None
            and minutes_to_tip is not None
            and minutes_to_tip > args.max_minutes_to_tip
        ):
            continue
        game["minutes_to_tip"] = round(minutes_to_tip, 2) if minutes_to_tip is not None else None
        pre_tip.append(game)
    skipped_started = len(schedule) - len(pre_tip)
    if skipped_started:
        print(f"  Pregame/window gate: skipped {skipped_started} games outside requested window")
    schedule = pre_tip
    schedule = attach_schedule_fatigue(schedule, target)
    market_odds = load_market_odds(target)
    schedule = attach_market_odds(schedule, market_odds)
    posted_props = load_sportsbook_props(target, schedule)
    if not posted_props:
        print("  [WARN] Sportsbook prop feed unavailable — trying PrizePicks fallback")
        posted_props = load_posted_props(target, schedule)

    result = run_pipeline(target, schedule, posted_props=posted_props)
    out_path = args.out or os.path.join(OUTPUT_DIR, f"predictions_{target}.json")

    def convert(o):
        if isinstance(o, (np.integer,)):  return int(o)
        if isinstance(o, (np.floating,)): return float(o)
        if isinstance(o, (np.bool_,)):    return bool(o)
        raise TypeError(f"Not serializable: {type(o)}")

    with open(out_path, "w") as f:
        json.dump(result, f, indent=2, default=convert)

    print(f"\n✅ Predictions written → {out_path}")
    print(f"   Games: {len(result['games'])} | Best bets: {len(result['best_bets'])}")
    for b in result["best_bets"][:3]:
        e = f"+{b['edge']}" if b['edge'] > 0 else str(b['edge'])
        print(f"  #{b['rank']} [{b['type']}] {b['play']}  {e} pts  {'★'*b['stars']}")
