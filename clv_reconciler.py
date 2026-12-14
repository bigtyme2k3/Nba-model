"""
clv_reconciler.py
-----------------
Sportsbook-specific NBA prop closing-line value (CLV) reconciliation.

Entry evidence comes from the immutable forward ledger. Closing evidence comes
from nba_prop_closing_snapshots.jsonl and is matched to the SAME sportsbook,
player, stat, side and game/date.

Positive line CLV is always defined as a better entry number:
  OVER 17.5 closing 18.5  -> +1.0
  UNDER 18.5 closing 17.5 -> +1.0

When the closing line is unchanged, price/no-vig probability CLV is also
reported:
  closing no-vig probability - entry no-vig probability
Positive means the market moved toward the side we entered.

Outputs
-------
data/tracking/nba_prop_clv.csv
data/tracking/nba_prop_clv_report.json
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from forward_ledger import EVIDENCE_EPOCH
from game_markets import timestamp, number, valid_price
from closing_capture import POLICY, MIN, MAX, MAX_TIP_DIFFERENCE
from teams import normalize_team

FORWARD = Path("data/history/nba_forward_predictions.jsonl")
CLOSES = Path("data/history/nba_prop_closing_snapshots.jsonl")
OUT_CSV = Path("data/tracking/nba_prop_clv.csv")
OUT_JSON = Path("data/tracking/nba_prop_clv_report.json")


def norm(value):
    return " ".join(str(value or "").strip().lower().replace("’","'").split())


def f(value, default=None):
    result = number(value)
    return default if result is None else result


def read_jsonl(path):
    rows=[]
    if not Path(path).exists():
        return rows
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def canonical_game(raw_game):
    raw_game = str(raw_game or "")
    parts = raw_game.split(" @ ")
    game = " @ ".join(normalize_team(part.strip()) for part in parts) if len(parts) == 2 else raw_game
    return norm(game)


def match_key(row):
    game = canonical_game(row.get("game"))
    return (
        str(row.get("date") or row.get("game_date") or ""),
        norm(game),
        norm(row.get("player")),
        str(row.get("stat") or "").upper(),
        norm(row.get("sportsbook_key") or row.get("book_key")),
        str(row.get("side") or "").upper(),
    )


def close_rejection_reason(row, entry_generated=None):
    """Legacy observations retain their historical rule; strict rows require both clocks."""
    mins = f(row.get("minutes_to_tip"))
    strict = row.get("capture_policy") == POLICY
    if mins is None or not (MIN <= mins <= MAX if strict else 0 < mins <= 30):
        return "CAPTURE_OUTSIDE_WINDOW"
    if strict or entry_generated is not None:
        cap = timestamp(row.get("captured_at_utc"))
        tip = timestamp(row.get("commence_time"))
        update = timestamp(row.get("book_last_update"))
        if not cap or not tip or not update:
            return "MISSING_OR_INVALID_CAPTURE_TIMESTAMP"
        if cap >= tip:
            return "CAPTURE_AT_OR_AFTER_TIP"
        if not 0 <= (cap-update).total_seconds() <= 1800:
            return "STALE_OR_FUTURE_MARKET_UPDATE"
        if entry_generated is not None:
            entry_time = timestamp(entry_generated)
            if not entry_time:
                return "MISSING_OR_INVALID_ENTRY_TIMESTAMP"
            if cap < entry_time:
                return "CAPTURE_BEFORE_ENTRY"
        if strict:
            espn = timestamp(row.get("schedule_commence_time"))
            provider = timestamp(row.get("provider_commence_time"))
            checked = timestamp(row.get("schedule_verified_at_utc"))
            actual = (tip-cap).total_seconds()/60
            if (not all((espn, provider, checked)) or not row.get("schedule_event_id")
                    or tip != min(espn, provider)
                    or abs((espn-provider).total_seconds()) > MAX_TIP_DIFFERENCE*60
                    or not MIN <= actual <= MAX or abs(actual-mins) > 0.001
                    or not cap <= checked or not MIN <= (tip-checked).total_seconds()/60 <= MAX):
                return "INVALID_DUAL_SOURCE_CUTOFF"
            if (f(row.get("line")) is None or not valid_price(row.get("price"))
                    or f(row.get("no_vig_probability")) is None
                    or not 0 < f(row.get("no_vig_probability")) < 1):
                return "INVALID_PAIRED_QUOTE"
    return None


def select_close_detail(candidates, entry_generated=None):
    rejected = Counter()
    valid = []
    for row in candidates:
        reason = close_rejection_reason(row, entry_generated)
        if reason:
            rejected[reason] += 1
        else:
            valid.append(row)
    if not valid:
        reason = (next(iter(rejected)) if len(rejected) == 1
                  else "MULTIPLE_INVALID_CAPTURE_REASONS" if rejected
                  else "NO_EXACT_BOOK_PLAYER_STAT_SIDE")
        return None, reason, rejected
    # Prefer schedule-verified evidence to an older unverified observation.
    strict = [row for row in valid if row.get("capture_policy") == POLICY]
    pool = strict or valid
    best = min(pool, key=lambda row: f(row.get("minutes_to_tip")))
    nearest = [row for row in pool if f(row.get("minutes_to_tip")) == f(best.get("minutes_to_tip"))
               and row.get("captured_at_utc") == best.get("captured_at_utc")]
    if len({(f(row.get("line")), f(row.get("price"))) for row in nearest}) > 1:
        rejected["AMBIGUOUS_LATEST_CLOSE"] += len(nearest)
        return None, "AMBIGUOUS_LATEST_CLOSE", rejected
    return best, None, rejected


def select_close(candidates, entry_generated=None):
    """Closest valid pre-tip snapshot; ambiguity never picks a convenient line."""
    return select_close_detail(candidates, entry_generated)[0]

def line_clv(entry_line, close_line, side):
    e=f(entry_line); c=f(close_line)
    if e is None or c is None:
        return None
    side=str(side or "").upper()
    if side=="OVER":
        return c-e
    if side=="UNDER":
        return e-c
    return None


def summarize(rows, field):
    groups=defaultdict(list)
    for r in rows:
        key=str(r.get(field) or "UNKNOWN")
        groups[key].append(r)
    out={}
    for key,vals in sorted(groups.items()):
        matched=[r for r in vals if r.get("close_matched")]
        line_vals=[f(r.get("line_clv")) for r in matched]
        line_vals=[x for x in line_vals if x is not None]
        price_vals=[
            f(r.get("same_line_price_clv_probability"))
            for r in matched
            if r.get("same_line")
        ]
        price_vals=[x for x in price_vals if x is not None]
        resolved=[r for r in matched if r.get("beat_close") in {True,False}]
        out[key]={
            "entries":len(vals),
            "matched_closes":len(matched),
            "match_rate":round(len(matched)/len(vals),4) if vals else None,
            "avg_line_clv":round(sum(line_vals)/len(line_vals),4) if line_vals else None,
            "positive_line_clv_rate":(
                round(sum(x>0 for x in line_vals)/len(line_vals),4) if line_vals else None
            ),
            "same_line_price_rows":len(price_vals),
            "avg_same_line_price_clv_probability":(
                round(sum(price_vals)/len(price_vals),5) if price_vals else None
            ),
            "beat_close_rows":len(resolved),
            "beat_close_rate":(
                round(sum(bool(r.get("beat_close")) for r in resolved)/len(resolved),4)
                if resolved else None
            ),
        }
    return out


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--date", default=None)
    args=parser.parse_args()

    entries=[
        r for r in read_jsonl(FORWARD)
        if r.get("evidence_epoch")==EVIDENCE_EPOCH
        and str(r.get("market","")).upper()=="PROP"
        and r.get("decision")=="BET"
        and norm(r.get("sportsbook_key"))
    ]
    if args.date:
        entries=[r for r in entries if str(r.get("date"))==str(args.date)]

    closes=read_jsonl(CLOSES)
    if args.date:
        closes=[r for r in closes if str(r.get("game_date"))==str(args.date)]

    close_map=defaultdict(list)
    for row in closes:
        close_map[match_key(row)].append(row)

    out=[]
    game_keys = {match_key(row)[:2] for row in closes}
    rejection_counts = Counter()
    for entry in entries:
        key=match_key(entry)
        entry_generated = entry.get("prediction_generated_at_utc")
        candidates = close_map.get(key, [])
        if not timestamp(entry_generated):
            close, reason, rejected = None, "MISSING_OR_INVALID_ENTRY_TIMESTAMP", Counter()
        elif key[:2] not in game_keys:
            close, reason, rejected = None, "NO_CAPTURE_FOR_GAME", Counter()
        else:
            close, reason, rejected = select_close_detail(candidates, entry_generated)
        rejection_counts.update(rejected)
        base={
            "prediction_id":entry.get("prediction_id"),
            "model_artifact_id":entry.get("model_artifact_id"),
            "model_family_id":entry.get("model_family_id"),
            "ranking_key":entry.get("ranking_key"),
            "date":entry.get("date"),
            "game":entry.get("game"),
            "player":entry.get("player"),
            "stat":entry.get("stat"),
            "side":entry.get("side"),
            "sportsbook":entry.get("sportsbook"),
            "sportsbook_key":entry.get("sportsbook_key"),
            "entry_line":entry.get("line"),
            "entry_odds":entry.get("odds"),
            "entry_market_probability":entry.get("market_probability"),
            "entry_model_probability":entry.get("model_probability"),
            "entry_ev":entry.get("ev"),
            "entry_generated_at_utc":entry.get("prediction_generated_at_utc"),
            "close_matched":bool(close),
            "missing_close_reason": None if close else reason,
            "close_capture_policy": (close.get("capture_policy") or "LEGACY_PROVIDER_TIP_ONLY") if close else None,
            "close_schedule_event_id": close.get("schedule_event_id") if close else None,
            "close_schedule_commence_time": close.get("schedule_commence_time") if close else None,
            "close_provider_commence_time": close.get("provider_commence_time") if close else None,
            "close_line":None,
            "close_odds":None,
            "close_market_probability":None,
            "close_minutes_to_tip":None,
            "close_captured_at_utc":None,
            "line_clv":None,
            "same_line":None,
            "same_line_price_clv_probability":None,
            "beat_close":None,
            "clv_basis":"EXACT_BOOK_PLAYER_STAT_SIDE",
        }
        if close:
            lc=line_clv(entry.get("line"),close.get("line"),entry.get("side"))
            same=(
                f(entry.get("line")) is not None
                and f(close.get("line")) is not None
                and abs(f(entry.get("line"))-f(close.get("line"))) < 1e-9
            )
            entry_mp=f(entry.get("market_probability"))
            close_mp=f(close.get("no_vig_probability"))
            price_clv=(close_mp-entry_mp) if same and entry_mp is not None and close_mp is not None else None

            # A line move dominates. If the line is unchanged, use no-vig price move.
            beat=None
            if lc is not None and abs(lc) > 1e-9:
                beat=lc>0
            elif price_clv is not None and abs(price_clv) > 0.001:
                beat=price_clv>0
            elif lc is not None or price_clv is not None:
                beat=False

            base.update({
                "close_line":close.get("line"),
                "close_odds":close.get("price"),
                "close_market_probability":close.get("no_vig_probability"),
                "close_minutes_to_tip":close.get("minutes_to_tip"),
                "close_captured_at_utc":close.get("captured_at_utc"),
                "line_clv":round(lc,4) if lc is not None else None,
                "same_line":same,
                "same_line_price_clv_probability":(
                    round(price_clv,5) if price_clv is not None else None
                ),
                "beat_close":beat,
            })
        out.append(base)

    OUT_CSV.parent.mkdir(parents=True,exist_ok=True)
    pd.DataFrame(out).to_csv(OUT_CSV,index=False)

    matched=[r for r in out if r.get("close_matched")]
    line_vals=[f(r.get("line_clv")) for r in matched]
    line_vals=[x for x in line_vals if x is not None]
    price_vals=[
        f(r.get("same_line_price_clv_probability"))
        for r in matched if r.get("same_line")
    ]
    price_vals=[x for x in price_vals if x is not None]
    resolved=[r for r in matched if r.get("beat_close") in {True,False}]

    verified = [r for r in out if r.get("close_capture_policy") == POLICY]
    report={
        "verified_capture_policy": POLICY,
        "verified_matched_closes": len(verified),
        "legacy_matched_closes": len(matched) - len(verified),
        "missing_reason_counts": dict(Counter(r["missing_close_reason"] for r in out if not r["close_matched"])),
        "exact_candidate_rejection_counts": dict(rejection_counts),
        "capture_receipt_status_counts": receipt_status_counts(args.date),
        "status":("READY" if matched else "NO_MATCHED_CLOSES") if entries else "NO_FORWARD_PROP_BETS",
        "coverage_by_slate": closing_coverage(read_jsonl(FORWARD), closes),
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "date_filter":args.date,
        "evidence_epoch":EVIDENCE_EPOCH,
        "forward_prop_bets":len(entries),
        "matched_closes":len(matched),
        "match_rate":round(len(matched)/len(entries),4) if entries else None,
        "avg_line_clv":round(sum(line_vals)/len(line_vals),4) if line_vals else None,
        "positive_line_clv_rate":(
            round(sum(x>0 for x in line_vals)/len(line_vals),4) if line_vals else None
        ),
        "same_line_price_rows":len(price_vals),
        "avg_same_line_price_clv_probability":(
            round(sum(price_vals)/len(price_vals),5) if price_vals else None
        ),
        "beat_close_rows":len(resolved),
        "beat_close_rate":(
            round(sum(bool(r.get("beat_close")) for r in resolved)/len(resolved),4)
            if resolved else None
        ),
        "by_sportsbook":summarize(out,"sportsbook_key"),
        "by_stat":summarize(out,"stat"),
        "by_model_artifact":summarize(out,"model_artifact_id"),
        "by_model_family":summarize(out,"model_family_id"),
        "verified_by_model_family":verified_family_summary(out),
        "output_csv":str(OUT_CSV),
        "policy":(
            "EXACT_SPORTSBOOK_MATCH_ONLY; CLOSEST_PRETIP_SNAPSHOT; "
            "POSITIVE_LINE_CLV_MEANS_ENTRY_BEAT_CLOSE; "
            "SAME_LINE_PRICE_CLV_USES_NO_VIG_PROBABILITY_MOVE"
        ),
    }
    OUT_JSON.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report,indent=2))


def verified_family_summary(rows):
    """Keep the full forward denominator, but only strict matches count for promotion."""
    scoped = []
    for row in rows:
        if row.get("close_capture_policy") == POLICY:
            scoped.append(row)
        else:
            scoped.append({**row, "close_matched": False, "line_clv": None,
                           "same_line_price_clv_probability": None, "beat_close": None})
    result = summarize(scoped, "model_family_id")
    groups = defaultdict(list)
    for row in scoped:
        groups[str(row.get("model_family_id") or "UNKNOWN")].append(row)
    for family, vals in groups.items():
        result[family]["by_sportsbook"] = summarize(vals, "sportsbook_key")
        result[family]["by_stat"] = summarize(vals, "stat")
    return result


def receipt_status_counts(target=None, root=Path("data/tracking/closing_receipts")):
    counts = Counter()
    for path in root.glob("*/*.json"):
        try:
            receipt = json.loads(path.read_text())
            if receipt.get("capture_policy") != POLICY or (target and receipt.get("date") != target):
                continue
            for attempt in receipt.get("attempts", []):
                counts[str(attempt.get("status") or "UNKNOWN")] += 1
        except (OSError, ValueError, TypeError):
            counts["UNREADABLE_RECEIPT"] += 1
    return dict(counts)


def closing_coverage(entries, closes):
    """Distinguish observed coverage from independently schedule-verified coverage."""
    expected, captured, verified = defaultdict(set), defaultdict(set), defaultdict(set)
    for path in Path("data/tracking/closing_schedule").glob("*.json"):
        schedule = json.loads(path.read_text())
        expected[str(schedule["date"])].update(canonical_game(g["game"]) for g in schedule.get("games", []))
    for row in entries:
        if row.get("evidence_epoch") == EVIDENCE_EPOCH and row.get("date"):
            expected[str(row["date"])].add(canonical_game(row.get("game")))
    for row in closes:
        if select_close([row]):
            day, game = str(row.get("game_date")), canonical_game(row.get("game"))
            captured[day].add(game)
            if row.get("capture_policy") == POLICY:
                verified[day].add(game)
    return {day: {"observed_games": len(games), "captured_games": len(games & captured[day]),
                  "missing_games": sorted(games - captured[day]),
                  "verified_captured_games": len(games & verified[day]),
                  "legacy_only_captured_games": len((games & captured[day]) - verified[day]),
                  "verified_missing_games": sorted(games - verified[day])}
            for day, games in sorted(expected.items())}

if __name__=="__main__":
    main()
