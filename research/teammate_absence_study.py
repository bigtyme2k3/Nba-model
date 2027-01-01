"""Read-only retrospective absence coverage and prior-only conditional-rate audit."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import random
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from minutes_calibration import actual_stat, box_index, norm, number, pretip, stamp, truth

STATS = ("PTS", "REB", "AST", "THREES", "PRA")
PROSPECTIVE_FROM = "2026-12-25"
DONOR_WINDOW = 10
DONOR_MIN_GAMES = 5
DONOR_MIN_MINUTES = 100
RATE_WINDOW = 20
RATE_MIN_GAMES = 3
RATE_MIN_MINUTES = 60
MAX_AGE = timedelta(hours=18)
DRAWS, SEED = 2000, 20261224
MIN_REVIEW_DATES, MIN_REVIEW_ROWS = 14, 200
SNAPSHOT_RE = re.compile(r"injuries_(\d{8}T\d{6}Z)(?:_\d+)?\.csv\.gz")


def read_csv(path, compressed=False):
    opener = gzip.open if compressed else open
    with opener(path, "rt", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def team_label(r):
    return norm(f'{r.get("team_location", "")} {r.get("team_name", "")}')


def valid_play(r):
    m = number(r.get("minutes"))
    return m is not None and m > 0 and not truth(r.get("did_not_play"))


def rate_value(r, stat):
    v = actual_stat(r, stat)
    return v if v is not None and v >= 0 else None


def season_schedule(root, season):
    p = root/"data/raw"/f"espn_current_schedule_{season}.csv"
    games = {}
    for r in read_csv(p):
        gid = r.get("game_id")
        if not gid:
            continue
        value = (r.get("game_date"), str(r.get("season")) == str(season)
                 and str(r.get("season_type")) == "2")
        games[gid] = value if gid not in games else None
    return games


def dated_boxes(root, season, end):
    """Consolidated played history plus dated boxes for missing whole game IDs."""
    raw = root/"data/raw"
    data = read_csv(raw/f"espn_current_player_box_{season}.csv")
    base_ids = {r.get("game_id") for r in data}
    for p in sorted(raw.glob("result_player_box_*.csv")):
        d = p.stem[-10:]
        if d > end:
            continue
        data.extend(r for r in read_csv(p) if r.get("game_id") not in base_ids)
    return [r for r in data if r.get("game_date", "") <= end]


def load_archives(root, end):
    archives, tips = {}, {}
    for p in sorted((root/"data/tracking/execution_daily").glob("*.json")):
        d = p.stem
        if d > end:
            continue
        rows = json.loads(p.read_text(encoding="utf-8"))["rows"]
        archives[d] = rows
        for r in rows:
            gen = r.get("execution_generated_at_utc") or r.get("prediction_generated_at_utc")
            if r.get("date") != d or not norm(r.get("game")) or not pretip(gen, r.get("commence_time")):
                continue
            key = (d, norm(r["game"]))
            t = stamp(r["commence_time"])
            # Earliest verified scheduled tip is conservative when times differ.
            tips[key] = min(t, tips.get(key, t))
    return archives, tips


def select_forecasts(rows, day):
    by_key, counts = defaultdict(list), Counter()
    for r in rows:
        if r.get("market") != "PROP" or r.get("stat") not in STATS or r.get("date") != day:
            continue
        counts["archive_stat_rows"] += 1
        gen = r.get("execution_generated_at_utc") or r.get("prediction_generated_at_utc")
        if not pretip(gen, r.get("commence_time")) or not norm(r.get("game")) or not norm(r.get("player")):
            counts["invalid_timestamp_or_identity"] += 1
            continue
        by_key[(norm(r["game"]), norm(r["player"]), r["stat"])].append((stamp(gen), r))
    chosen = {}
    for key, items in by_key.items():
        last = max(t for t, _ in items)
        rs = [r for t, r in items if t == last]
        if any(len({number(r.get(f)) for r in rs}) != 1 for f in ("projection", "projected_minutes")):
            counts["conflicting_latest_snapshot"] += 1
            continue
        r = sorted(rs, key=lambda x: (str(x.get("execution_snapshot_id", "")), str(x.get("prediction_id", ""))))[0]
        p, m = number(r.get("projection")), number(r.get("projected_minutes"))
        if p is None or p < 0 or m is None or not 0 < m <= 48:
            counts["invalid_projection_or_minutes"] += 1
            continue
        chosen[key] = r
    counts["selected"] = len(chosen)
    return chosen, counts


class Reports:
    def __init__(self, root):
        self.raw = root/"data/raw"

    @lru_cache(maxsize=None)
    def file_rows(self, path, compressed):
        return read_csv(path, compressed)

    @lru_cache(maxsize=None)
    def get(self, day, cutoff, allow_dated=False):
        """Latest complete snapshot available by cutoff; no older-positive fallback."""
        if cutoff is None:
            return None, "no_verified_cutoff"
        choices = []
        for path in (self.raw/"injury_snapshots"/day).glob("*.csv.gz"):
            m = SNAPSHOT_RE.fullmatch(path.name)
            if m is None:
                continue
            # Filename has second precision; upper-bound availability conservatively.
            taken = datetime.strptime(m.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc) + timedelta(seconds=1)
            if taken <= cutoff:
                choices.append((taken, path))
        if choices:
            latest = max(t for t, _ in choices)
            paths = [p for t, p in choices if t == latest]
            if len(paths) != 1 or cutoff-latest > MAX_AGE:
                return None, "ambiguous_or_stale_snapshot"
            rows = self.file_rows(paths[0], True)
            stamps = [stamp(r.get("scraped_at")) for r in rows]
            if not rows or not all(t is not None and t <= latest for t in stamps) or not all(r.get("game_date") == day for r in rows):
                return None, "invalid_snapshot_rows"
            return (rows, latest, "immutable"), None
        if allow_dated:
            path = self.raw/f"injuries_{day}.csv"
            if path.is_file():
                rows = self.file_rows(path, False)
                stamps = [stamp(r.get("scraped_at")) for r in rows]
                if rows and all(t is not None for t in stamps):
                    latest = max(stamps)
                    if latest <= cutoff and cutoff-latest <= MAX_AGE and all(r.get("game_date") == day for r in rows):
                        # Daily report is a retrospective timestamped source, not immutable.
                        return (rows, latest, "dated"), None
        return None, "no_eligible_report"

    def out(self, day, cutoff, donor, allow_dated=False):
        batch, reason = self.get(day, cutoff, allow_dated)
        if reason:
            return None, reason
        rows, taken, kind = batch
        matches = [r for r in rows if norm(r.get("player")) == norm(donor["name"])]
        if len(matches) != 1:
            return None, "missing_or_ambiguous_donor_report"
        r = matches[0]
        scraped = stamp(r.get("scraped_at"))
        if (r.get("game_date") != day or scraped is None or scraped > taken
                or scraped > cutoff or cutoff-scraped > MAX_AGE):
            return None, "invalid_donor_report_timestamp"
        rid = str(r.get("player_id") or "").strip()
        team = norm(r.get("team"))
        if ((rid and rid != donor["id"]) or
                (team and team not in {donor["team"], donor["abbr"]})):
            return None, "report_identity_conflict"
        if (str(r.get("source", "")).lower() not in {"espn_league", "espn_team"}
                or str(r.get("status", "")).lower() != "out"
                or str(r.get("severity", "")).upper() != "OUT"
                or not truth(r.get("is_out"))):
            return None, "not_explicit_espn_out"
        return kind, None


class History:
    def __init__(self, records, schedule, tips, reports):
        self.reports, self.tips = reports, tips
        self.by_team, self.by_name, self.by_id = defaultdict(list), defaultdict(list), defaultdict(list)
        self.by_player_team = defaultdict(list)
        games = defaultdict(list)
        for r in records:
            gid = r.get("game_id")
            if gid and schedule.get(gid) == (r.get("game_date"), True):
                games[gid].append(r)
        self.games = {}
        for gid, rows in games.items():
            sides = defaultdict(set)
            for r in rows:
                if r.get("home_away") in ("home", "away") and team_label(r):
                    sides[r["home_away"]].add(team_label(r))
            if set(sides) != {"home", "away"} or any(len(s) != 1 for s in sides.values()):
                continue
            away, home = next(iter(sides["away"])), next(iter(sides["home"]))
            if away == home or len({r.get("game_date") for r in rows}) != 1:
                continue
            d = rows[0]["game_date"]
            by_id = {}
            for r in rows:
                pid = str(r.get("player_id") or "").strip()
                if pid:
                    by_id[pid] = r if pid not in by_id else None
            game = {"date": d, "id": gid, "name": away+home,
                    "by_id": by_id, "teams": (away, home)}
            self.games[gid] = game
            for team in (away, home):
                self.by_team[team].append(game)
            for pid, r in by_id.items():
                if r is None or not valid_play(r):
                    continue
                row = {**r, "id": pid, "team": team_label(r), "date": d, "gid": gid}
                self.by_name[norm(r.get("player_name"))].append(row)
                self.by_id[pid].append(row)
                self.by_player_team[pid, row["team"]].append(row)
        for mapping in (self.by_team, self.by_name, self.by_id, self.by_player_team):
            for rows in mapping.values():
                rows.sort(key=lambda r: (r["date"], r.get("gid", r["id"])))

    def recent(self, rows, day, n):
        a = [r for r in rows if r["date"] < day][-n:]
        return a if len({r["date"] for r in a}) == len(a) else None

    def prior_member(self, donor, day):
        past = self.recent(self.by_id[donor["id"]], day, 2)
        unique = {r["id"] for r in self.by_name[norm(donor["name"])] if r["date"] < day}
        return bool(past and past[-1]["team"] == donor["team"] and unique == {donor["id"]})

    @lru_cache(maxsize=None)
    def target_donor(self, day, game_name, player, stat):
        """Rank only earlier completed same-team games; never consult target roster."""
        sides = str(game_name).split(" @ ")
        if len(sides) != 2 or norm(sides[0]) == norm(sides[1]):
            return None, "invalid_matchup"
        players = [r for r in self.by_name[norm(player)] if r["date"] < day]
        ids = {r["id"] for r in players}
        if len(ids) != 1:
            return None, "unknown_or_ambiguous_prior_recipient"
        recent = self.recent(players, day, 2)
        if not recent:
            return None, "ambiguous_prior_recipient"
        rec = recent[-1]
        if rec["team"] not in {norm(s) for s in sides}:
            return None, "prior_recipient_team_not_in_matchup"
        games = self.recent(self.by_team[rec["team"]], day, DONOR_WINDOW)
        if games is None or len(games) < DONOR_MIN_GAMES:
            return None, "insufficient_prior_team_games"
        candidates = {}
        for g in games:
            for pid, r in g["by_id"].items():
                if r is None or pid == rec["id"] or team_label(r) != rec["team"] or not valid_play(r):
                    continue
                v = rate_value(r, stat)
                if v is None:
                    continue
                # Last encountered prior name is used; totals independent of name.
                a = candidates.setdefault(pid, {"id": pid, "team": rec["team"], "abbr": norm(r.get("team_abbr")),
                                                   "n": 0, "minutes": 0., "stat": 0.})
                a["name"] = r["player_name"]
                a["n"] += 1
                a["minutes"] += number(r["minutes"])
                a["stat"] += v
        donors = [a for a in candidates.values() if a["n"] >= DONOR_MIN_GAMES
                  and a["minutes"] >= DONOR_MIN_MINUTES and self.prior_member(a, day)]
        if not donors:
            return None, "no_qualified_prior_donor"
        donor = sorted(donors, key=lambda r: (-r["stat"], r["id"]))[0]
        return {"recipient_id": rec["id"], "team": rec["team"], "donor": donor}, None

    def observed_status(self, game, donor, cutoff, allow_dated):
        """Box evidence wins. A missing record is NOT absence by itself."""
        if donor["id"] in game["by_id"]:
            r = game["by_id"][donor["id"]]
            if r is None or team_label(r) != donor["team"]:
                return "UNKNOWN"
            if valid_play(r):
                return "WITH"
            minutes = number(r.get("minutes"))
            if truth(r.get("did_not_play")) and minutes is not None and minutes > 0:
                return "UNKNOWN"
            if truth(r.get("did_not_play")) or minutes == 0:
                return "WITHOUT_BOX"
            return "UNKNOWN"
        if not self.prior_member(donor, game["date"]):
            return "UNKNOWN"
        kind, _ = self.reports.out(game["date"], cutoff, donor, allow_dated)
        return "WITHOUT_"+kind.upper() if kind else "UNKNOWN"

    @lru_cache(maxsize=None)
    def historical_profile(self, day, recipient, team, donor_id, donor_name, donor_abbr, stat):
        donor = {"id": donor_id, "name": donor_name, "team": team, "abbr": donor_abbr}
        rows = self.recent(self.by_player_team[recipient, team], day, RATE_WINDOW)
        groups = defaultdict(lambda: [0., 0., 0])
        if rows is None:
            return None
        for r in rows:
            value = rate_value(r, stat)
            if value is None:
                continue
            g = self.games[r["gid"]]
            status = self.observed_status(g, donor, self.tips.get((g["date"], g["name"])), True)
            groups[status][0] += value
            groups[status][1] += number(r["minutes"])
            groups[status][2] += 1
        w = groups["WITH"]
        wo = [sum(groups[k][i] for k in ("WITHOUT_BOX", "WITHOUT_IMMUTABLE", "WITHOUT_DATED")) for i in range(3)]
        if min(w[1], wo[1]) < RATE_MIN_MINUTES or min(w[2], wo[2]) < RATE_MIN_GAMES:
            return None
        return {"with_rate": w[0]/w[1], "without_rate": wo[0]/wo[1],
                "pooled_rate": (w[0]+wo[0])/(w[1]+wo[1]),
                "with_games": w[2], "without_games": wo[2], "unknown_games": groups["UNKNOWN"][2]}


def grade_row(box, stat):
    if box is None:
        return None, "missing_or_ambiguous_actual"
    if not valid_play(box):
        return None, "dnp_or_invalid_minutes"
    value = rate_value(box, stat)
    return (value, None) if value is not None else (None, "missing_actual_stat")


def metric(rows, k):
    e = [r[k]-r["actual"] for r in rows]
    return {"n": len(e), "mae": statistics.mean(map(abs, e)) if e else None,
            "bias": statistics.mean(e) if e else None}


def paired_ci(rows, a, b):
    blocks = defaultdict(lambda: [0., 0])
    for r in rows:
        x = blocks[r["date"]]
        x[0] += abs(r[a]-r["actual"])-abs(r[b]-r["actual"])
        x[1] += 1
    days = sorted(blocks)
    if not days:
        return {"dates": 0, "difference": None, "ci95": None}
    diff = sum(x[0] for x in blocks.values())/len(rows)
    if len(days) < 2:
        return {"dates": len(days), "difference": diff, "ci95": None}
    rng = random.Random(SEED)
    sims = []
    for _ in range(DRAWS):
        v = [blocks[rng.choice(days)] for _ in days]
        sims.append(sum(x[0] for x in v)/sum(x[1] for x in v))
    sims.sort()
    return {"dates": len(days), "difference": diff, "ci95": [sims[int(.025*DRAWS)], sims[int(.975*DRAWS)-1]]}


def summarize_obs(rows):
    counts = Counter(r["observed"] for r in rows)
    pairs = defaultdict(lambda: defaultdict(lambda: [0., 0., 0]))
    for r in rows:
        if r["observed"] == "UNKNOWN":
            continue
        group = "with" if r["observed"] == "WITH" else "without"
        x = pairs[r["team"], r["recipient_id"], r["donor_id"]][group]
        x[0] += r["actual"]
        x[1] += r["actual_minutes"]
        x[2] += 1
    eligible = [(v["with"], v["without"]) for v in pairs.values()
                if min(v["with"][1], v["without"][1]) >= RATE_MIN_MINUTES
                and min(v["with"][2], v["without"][2]) >= RATE_MIN_GAMES]
    differences = [36*(b[0]/b[1]-a[0]/a[1]) for a, b in eligible]
    outs = [r for r in rows if r["pregame_out"]]
    source_counts = Counter(r["v1_donor_source"] for r in outs)
    return {"n": len(rows), "status": dict(counts), "qualified_pairs": len(eligible),
            "pref_forecast_immutable_out": len(outs), "v1_out": metric(outs, "v1"),
            "out_v1_vacancy_source": dict(source_counts),
            "pair_with_games": sum(a[2] for a, _ in eligible),
            "pair_without_games": sum(b[2] for _, b in eligible),
            "mean_pair_rate_diff_per36": statistics.mean(differences) if differences else None}


def summarize_prediction(rows, prospective=False):
    vs_v1 = paired_ci(rows, "conditional", "v1")
    vs_pooled = paired_ci(rows, "conditional", "pooled")
    dates = len({r["date"] for r in rows})
    gate = (prospective and len(rows) >= MIN_REVIEW_ROWS and dates >= MIN_REVIEW_DATES
            and all(v["ci95"] is not None and v["ci95"][1] < 0 for v in (vs_v1, vs_pooled)))
    return {"eligible_for_review_only": gate, "n": len(rows), "dates": len({r["date"] for r in rows}),
            "metrics": {k: metric(rows, k) for k in ("v1", "pooled", "conditional")},
            "paired_vs_v1": vs_v1,
            "paired_vs_pooled": vs_pooled,
            "out_but_played": sum(r["observed"] == "WITH" for r in rows)}


def run(root, start, end, season=2026):
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    if a.isoformat() != start or b.isoformat() != end or b < a or (b-a).days > 119:
        raise ValueError("Require exact ISO dates, ordered range <=120 days")
    if start < PROSPECTIVE_FROM <= end:
        raise ValueError("Separate exploratory and prospective ranges")
    schedule = season_schedule(root, season)
    archives, tips = load_archives(root, end)
    reports = Reports(root)
    hist = History(dated_boxes(root, season, end), schedule, tips, reports)
    observed, predicted, coverage = [], [], []
    while a <= b:
        day = a.isoformat()
        counts = Counter()
        if day not in archives:
            counts["missing_execution_file"] += 1
        chosen, sc = select_forecasts(archives.get(day, []), day)
        counts.update(sc)
        # Current donor selection, current OUT status and history are fixed
        # before opening the current dated grading file.
        features = {}
        for key, r in chosen.items():
            context, reason = hist.target_donor(day, r["game"], r["player"], r["stat"])
            if reason:
                features[key] = (None, reason)
                continue
            donor = context["donor"]
            gen = stamp(r.get("execution_generated_at_utc") or r.get("prediction_generated_at_utc"))
            evidence, _ = reports.out(day, gen, donor, False)
            profile = hist.historical_profile(day, context["recipient_id"], context["team"], donor["id"],
                                              donor["name"], donor["abbr"], r["stat"]) if evidence else None
            features[key] = ({**context, "out": evidence, "profile": profile, "gen": gen}, None)
        actual_path = root/"data/raw"/f"result_player_box_{day}.csv"
        if chosen and not actual_path.is_file():
            counts["missing_actual_file"] += 1
        elif chosen:
            actual_rows = read_csv(actual_path)
            boxes = box_index(actual_rows, day)
            # Explicit donor game roster from dated grading file, not consolidated.
            by_game = defaultdict(dict)
            for r in actual_rows:
                gid, pid = r.get("game_id"), str(r.get("player_id") or "")
                if gid and pid:
                    by_game[gid][pid] = r if pid not in by_game[gid] else None
            for key, r in chosen.items():
                box = boxes.get(key[:2])
                value, reason = grade_row(box, r["stat"])
                if reason:
                    counts[reason] += 1
                    continue
                gid = box.get("game_id")
                if schedule.get(gid) != (day, True):
                    counts["unknown_or_nonregular_schedule"] += 1
                    continue
                counts["graded_v1"] += 1
                f, reason = features[key]
                if reason:
                    counts[reason] += 1
                    continue
                if f["recipient_id"] != str(box.get("player_id")) or f["team"] != team_label(box):
                    counts["recipient_identity_mismatch"] += 1
                    continue
                donor = f["donor"]
                g = {"date": day, "by_id": by_game[gid]}
                # Retrospective coverage permits timestamped dated report before
                # forecast; current prediction eligibility still immutable only.
                status = hist.observed_status(g, donor, f["gen"], True)
                row = {"date": day, "stat": r["stat"], "recipient_id": f["recipient_id"],
                       "team": f["team"], "donor_id": donor["id"], "actual": value,
                       "actual_minutes": number(box["minutes"]), "v1": number(r["projection"]),
                       "observed": status, "pregame_out": bool(f["out"]),
                       "v1_donor_source": ("unknown" if r.get("vacancy_sources") is None else
                           "listed" if norm(donor["name"]) in {norm(n) for n in str(r["vacancy_sources"]).split("|")}
                           else "not_listed")}
                observed.append(row)
                counts["observed_"+status] += 1
                if f["out"]:
                    counts["pref_forecast_immutable_out"] += 1
                    if status == "WITH":
                        counts["out_but_played"] += 1
                    profile = f["profile"]
                    if profile is None:
                        counts["out_insufficient_prior_split"] += 1
                    else:
                        m = number(r["projected_minutes"])
                        predicted.append({**row, "pooled": profile["pooled_rate"]*m,
                                          "conditional": profile["without_rate"]*m})
                        counts["matched_prediction"] += 1
        coverage.append({"date": day, "counts": dict(counts)})
        a += timedelta(days=1)
    result = {s: {"observed": summarize_obs([r for r in observed if r["stat"] == s]),
                  "prediction": summarize_prediction([r for r in predicted if r["stat"] == s], start >= PROSPECTIVE_FROM)}
              for s in STATS}
    return {"policy": "READ_ONLY_NO_PRODUCTION_AUTHORITY", "period": "PROSPECTIVE" if start >= PROSPECTIVE_FROM else "EXPLORATORY",
            "start": start, "end": end, "coverage": coverage,
            "totals": dict(sum((Counter(r["counts"]) for r in coverage), Counter())),
            "by_stat": result, "limitations": ["Conditional on recipient played and priced archived forecast.",
              "Absence observations are descriptive, not causal; missing is unknown.",
              "Dated historical report fallback is timestamped but not immutable.",
              "No probability, pricing, roster, training or production changes."]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=Path("."))
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--season", type=int, default=2026)
    a = p.parse_args()
    print(json.dumps(run(a.root, a.start, a.end, a.season), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
