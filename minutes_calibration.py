"""Read-only minutes calibration from archived predictions and final ESPN box scores.

Morning = saved dated prediction file (not necessarily the first immutable run).
Adjusted = latest valid pre-tip execution per player in reconciled execution_daily.
One observation per player/game/phase; prop markets never multiply minutes samples.
No model, odds, ledger or calibration weights are modified.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import math
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from active_slate_date import resolve_target_date

STAT_FIELDS = {"PTS": "pts", "REB": "reb", "AST": "ast", "THREES": "threes_made"}


def norm(value):
    s = "".join(c for c in unicodedata.normalize("NFKD", str(value or "").casefold()) if c.isalnum())
    return s.replace("losangelesclippers", "laclippers")


def game_key(game, player):
    return norm(game), norm(player)


def number(x):
    try:
        n = float(x)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def stamp(x):
    try:
        t = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (ValueError, TypeError):
        return None


def pretip(generated, tip):
    a, b = stamp(generated), stamp(tip)
    return a is not None and b is not None and a < b


def read_json(path):
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def truth(value):
    return str(value).strip().lower() in {"true", "1", "yes"}


def box_index(rows, target):
    rows = list(rows)
    groups = defaultdict(dict)
    for r in rows:
        if r.get("game_date") != target or not r.get("game_id"):
            continue
        side = r.get("home_away")
        name = (str(r.get("team_location", "")) + " " + str(r.get("team_name", ""))).strip()
        if side in {"home", "away"} and name:
            groups[r["game_id"]].setdefault(side, set()).add(name)
    out = {}
    for r in rows:
        if r.get("game_date") != target:
            continue
        g = groups.get(r.get("game_id"), {})
        if set(g) != {"home", "away"} or any(len(v) != 1 for v in g.values()):
            continue
        game = next(iter(g["away"])) + " @ " + next(iter(g["home"]))
        key = game_key(game, r.get("player_name"))
        if not key[1]:
            continue
        if key in out:  # duplicate names or ambiguous result rows must not be silently joined
            out[key] = None
        else:
            out[key] = r
    return out


def early_rows(data, target):
    if data.get("date") != target:
        return {}
    out = {}
    for g in data.get("games", []):
        if not pretip(data.get("generated"), g.get("tip")):
            continue
        game = str(g.get("away", {}).get("name", "")) + " @ " + str(g.get("home", {}).get("name", ""))
        for p in g.get("props", []):
            key = game_key(game, p.get("player"))
            if number(p.get("proj_min")) is None or not key[1]:
                continue
            row = {"game": game, "player": p["player"], "projected": number(p["proj_min"]),
                   "base": number(p.get("base_proj_min")), "delta": number(p.get("opportunity_minutes_delta")),
                   "role": p.get("projected_role"), "risk": p.get("rotation_risk_band"),
                   "generated": data["generated"], "tip": g["tip"],
                   "stats": {s.upper(): number(v.get("pred")) for s, v in p.get("props", {}).items()}}
            out[key] = row if key not in out else None
    return {k: v for k, v in out.items() if v is not None}


def adjusted_rows(rows, target):
    """Deduplicate markets and select one latest *whole* player snapshot.
    A conflicting minutes value within the latest snapshot is excluded.
    """
    snapshots = defaultdict(list)
    for r in rows:
        generated = r.get("execution_generated_at_utc") or r.get("prediction_generated_at_utc")
        if (r.get("date") != target or r.get("market") != "PROP"
                or number(r.get("projected_minutes")) is None
                or not pretip(generated, r.get("commence_time"))):
            continue
        key = game_key(r.get("game"), r.get("player"))
        if all(key):
            snapshots[key].append((stamp(generated), r))
    out = {}
    for key, values in snapshots.items():
        last = max(t for t, _ in values)
        rs = [r for t, r in values if t == last]
        if len({number(r["projected_minutes"]) for r in rs}) != 1:
            continue
        r = rs[0]
        stat_values = defaultdict(set)
        for item in rs:
            stat_values[str(item.get("stat")).upper()].add(number(item.get("projection")))
        out[key] = {"game": r["game"], "player": r["player"], "projected": number(r["projected_minutes"]),
                    "base": number(r.get("base_projected_minutes")), "delta": number(r.get("opportunity_minutes_delta")),
                    "role": r.get("projected_role"), "risk": r.get("rotation_risk_band"),
                    "generated": last.isoformat(), "tip": r["commence_time"],
                    "stats": {s: next(iter(v)) for s, v in stat_values.items() if len(v) == 1}}
    return out


def actual_stat(box, stat):
    if stat == "PRA":
        values = [number(box.get(s)) for s in ("pts", "reb", "ast")]
        return sum(values) if None not in values else None
    return number(box.get(STAT_FIELDS.get(stat, "")))


def grade(predictions, actuals, target):
    rows = []
    for key, pred in predictions.items():
        box = actuals.get(key)
        actual = number(box.get("minutes")) if box else None
        status = "MATCHED" if actual is not None and actual > 0 and not truth(box.get("did_not_play")) else (
            "DNP" if box and truth(box.get("did_not_play")) else "MISSING_OR_AMBIGUOUS")
        error = pred["projected"] - actual if status == "MATCHED" else None
        stats = []
        if status == "MATCHED" and pred["projected"] > 0:
            for stat, projection in pred["stats"].items():
                observed = actual_stat(box, stat)
                if observed is None or projection is None:
                    continue
                scaled = projection * actual / pred["projected"]
                stats.append({"stat": stat, "projection": projection, "actual": observed,
                              "at_actual_minutes": round(scaled, 4),
                              "original_abs_error": abs(projection - observed),
                              "scaled_abs_error": abs(scaled - observed)})
        rows.append({**{k: v for k, v in pred.items() if k != "stats"}, "date": target,
                     "status": status, "actual": actual if status == "MATCHED" else None,
                     "error": error, "actual_starter": truth(box.get("starter")) if status == "MATCHED" else None,
                     "stat_diagnostic": stats})
    return rows


def mean(values):
    return round(sum(values) / len(values), 4) if values else None


def metrics(rows):
    matched = [r for r in rows if r["status"] == "MATCHED"]
    errors = [r["error"] for r in matched]
    base = [r for r in matched if r["base"] is not None]
    base_errors = [r["base"] - r["actual"] for r in base]
    return {"predicted": len(rows), "matched": len(matched),
            "dnp": sum(r["status"] == "DNP" for r in rows),
            "missing": sum(r["status"] == "MISSING_OR_AMBIGUOUS" for r in rows),
            "mae": mean([abs(e) for e in errors]), "bias_projected_minus_actual": mean(errors),
            "rmse": round(math.sqrt(sum(e*e for e in errors)/len(errors)), 4) if errors else None,
            "within_3": mean([abs(e) <= 3 for e in errors]), "within_5": mean([abs(e) <= 5 for e in errors]),
            "baseline_matched": len(base), "baseline_mae": mean([abs(e) for e in base_errors]),
            "adjusted_mae_on_baseline_sample": mean([abs(r["error"]) for r in base])}


def summarize(rows):
    groups = defaultdict(list)
    for r in rows:
        groups["projected_role:" + str(r["role"] or "UNKNOWN")].append(r)
        groups["risk:" + str(r["risk"] or "UNKNOWN")].append(r)
        delta = r["delta"]
        groups["opportunity:" + ("UP" if delta is not None and delta > 0.01 else
                                  "DOWN" if delta is not None and delta < -0.01 else
                                  "UNCHANGED" if delta is not None else "UNKNOWN")].append(r)
        if r["actual_starter"] is not None:
            groups["actual_role:" + ("STARTER" if r["actual_starter"] else "BENCH")].append(r)
    stats = defaultdict(list)
    for r in rows:
        for s in r["stat_diagnostic"]:
            stats[s["stat"]].append(s)
    return {"overall": metrics(rows), "splits": {k: metrics(v) for k, v in sorted(groups.items())},
            "stat_diagnostic": {k: {"n": len(v), "original_mae": mean([s["original_abs_error"] for s in v]),
                                   "actual_minutes_scaled_mae": mean([s["scaled_abs_error"] for s in v])}
                                for k, v in sorted(stats.items())}}


def identity(r):
    return r["date"], *game_key(r["game"], r["player"])


def paired(early, adjusted):
    a = {identity(r): r for r in early if r["status"] == "MATCHED"}
    b = {identity(r): r for r in adjusted if r["status"] == "MATCHED"}
    keys = a.keys() & b.keys()
    return {"n": len(keys), "morning": metrics([a[k] for k in keys]),
            "adjusted": metrics([b[k] for k in keys])}


def run(target, days=30, root=Path(".")):
    end = date.fromisoformat(target)
    all_early, all_adjusted, daily = [], [], []
    for i in reversed(range(days)):
        d = (end - timedelta(days=i)).isoformat()
        boxpath = root / "data/raw" / ("result_player_box_" + d + ".csv")
        if not boxpath.exists():
            daily.append({"date": d, "status": "NO_FINAL_BOX_FILE"})
            continue
        with boxpath.open(newline="", encoding="utf-8") as fh:
            actuals = box_index(csv.DictReader(fh), d)
        early = read_json(root / "predictions" / ("predictions_" + d + ".json"))
        execution = read_json(root / "data/tracking/execution_daily" / (d + ".json"))
        a = grade(early_rows(early, d), actuals, d)
        b = grade(adjusted_rows(execution.get("rows", []), d), actuals, d)
        all_early.extend(a)
        all_adjusted.extend(b)
        daily.append({"date": d, "status": "GRADED" if a or b else "NO_ELIGIBLE_PREDICTIONS",
                      "morning": metrics(a), "adjusted": metrics(b), "paired": paired(a, b)})
    last = [r for r in all_adjusted if r["date"] == target and r["status"] == "MATCHED"]
    return {"through_date": target, "lookback_calendar_days": days,
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "policy": "DIAGNOSTIC_ONLY_NO_MODEL_CHANGES",
            "morning": summarize(all_early), "adjusted": summarize(all_adjusted),
            "paired": paired(all_early, all_adjusted), "daily": daily,
            "latest_adjusted_players": sorted(last, key=lambda r: -abs(r["error"])),
            "limitations": ["Morning is the saved dated forecast, not guaranteed first observation.",
                            "Adjusted sample is priced props with retained execution rows, not the full rotation.",
                            "DNPs and unmatched or zero-minute results are counted separately, not treated as zero.",
                            "Actual-minutes scaling is a hindsight sensitivity diagnostic, not a deployable prediction.",
                            "No causal inference from one slate or from nonrandom matched samples."]}


def publish(report, root=Path(".")):
    tracking = root / "data/tracking/minutes_calibration.json"
    public = root / "docs/minutes"
    tracking.parent.mkdir(parents=True, exist_ok=True)
    public.mkdir(parents=True, exist_ok=True)
    tracking.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    e = lambda v: html.escape(str(v))
    def table(headers, rows):
        return "<div class='scroll'><table><thead><tr>" + "".join("<th>" + e(h) + "</th>" for h in headers) + \
            "</tr></thead><tbody>" + "".join("<tr>" + "".join("<td>" + e(v if v is not None else "—") +
            "</td>" for v in row) + "</tr>" for row in rows) + "</tbody></table></div>"
    def metricrow(name, m):
        return [name, m["matched"], m["mae"], m["bias_projected_minus_actual"],
                None if m["within_5"] is None else round(100*m["within_5"], 1),
                m["baseline_mae"], m["dnp"], m["missing"]]
    headers = ["Sample", "Matched", "MAE", "Bias", "Within 5 (%)", "Base MAE", "DNP", "Missing"]
    parts = [table(headers, [metricrow("Morning", report["morning"]["overall"]),
                             metricrow("Adjusted", report["adjusted"]["overall"]),
                             metricrow("Paired morning", report["paired"]["morning"]),
                             metricrow("Paired adjusted", report["paired"]["adjusted"])])]
    parts += ["<h2>Daily results</h2>", table(["Date", "Status", "Paired n", "Morning MAE", "Adjusted MAE"],
              [[d["date"], d["status"], d.get("paired", {}).get("n"),
                d.get("paired", {}).get("morning", {}).get("mae"),
                d.get("paired", {}).get("adjusted", {}).get("mae")] for d in reversed(report["daily"])])]
    parts += ["<h2>Adjusted rotation and opportunity splits</h2>",
              table(headers, [metricrow(k, m) for k, m in report["adjusted"]["splits"].items()])]
    parts += ["<h2>Stat sensitivity at actual minutes (hindsight only)</h2>",
              table(["Stat", "n", "Original MAE", "Scaled MAE"],
                    [[k, v["n"], v["original_mae"], v["actual_minutes_scaled_mae"]]
                     for k, v in report["adjusted"]["stat_diagnostic"].items()])]
    parts += ["<h2>Latest slate — adjusted player errors</h2>",
              table(["Player", "Game", "Projected", "Actual", "Error", "Projected role", "Actual starter"],
                    [[r["player"], r["game"], r["projected"], r["actual"], round(r["error"], 1),
                      r["role"], r["actual_starter"]] for r in report["latest_adjusted_players"]])]
    page = ("<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' "
            "content='width=device-width,initial-scale=1'><title>NBA Minutes Calibration</title>"
            "<style>body{background:#091017;color:#e7edf4;font:16px system-ui;max-width:1000px;margin:auto;padding:18px}"
            "a{color:#8bcaff}.scroll{overflow:auto}table{border-collapse:collapse;width:100%}td,th{padding:9px;"
            "border-bottom:1px solid #364452;text-align:left;white-space:nowrap}h2{margin-top:28px}</style>"
            "<a href='../index.html'>Back to NBA model</a><h1>Minutes Calibration</h1><p>Diagnostic only — through "
            + e(report["through_date"]) + " · " + e(report["lookback_calendar_days"]) + " calendar days.</p>"
            "<p>Positive bias means overprojected minutes. MAE is measured in minutes.</p>" + "".join(parts)
            + "<h2>Limitations</h2><ul>" + "".join("<li>" + e(s) + "</li>" for s in report["limitations"])
            + "</ul></html>")
    (public / "index.html").write_text(page, encoding="utf-8")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--date", default="")
    p.add_argument("--days", type=int, default=30)
    args = p.parse_args()
    if not 1 <= args.days <= 120:
        p.error("--days must be between 1 and 120")
    target = args.date or (date.fromisoformat(resolve_target_date()) - timedelta(days=1)).isoformat()
    report = run(target, args.days)
    publish(report)
    print(json.dumps({"through_date": target, "morning": report["morning"]["overall"],
                      "adjusted": report["adjusted"]["overall"], "paired": report["paired"]}, indent=2))


if __name__ == "__main__":
    main()
