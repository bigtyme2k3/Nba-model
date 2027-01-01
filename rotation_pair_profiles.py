"""Descriptive, prior-only with/without teammate profiles (not a forecast).

Keep the frozen R0/R1 allocator unchanged. Nonappearance in a valid team box is
not confirmed injury, roster membership, a causal effect or actual substitution.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from minutes_calibration import norm, number, stamp, pretip
from minutes_structural_study import LOG_COLUMNS, prior_profiles
from rotation_intelligence_study import (
    LOOKBACK_GAMES, MIN_WITH, MIN_WITHOUT, PARTICIPATION_GAMES, SHRINK,
    RotationHistory, identities_for, pid, statuses,
)
from teams import TEAM_ALIASES

ET = ZoneInfo("America/New_York")
COUNT_STATS = ("pts", "reb", "ast", "threes", "pra", "fga", "fta", "threes_att")
FIELDS = ("minutes", *COUNT_STATS, "starter_rate", "usage_share")
RATE_WINDOWS = (5, 10, 20)
OPPORTUNITY_FIELDS = ("fga", "threes_att", "fta", "ast", "reb")
SEVERITIES = {"OUT", "DOUBTFUL", "QUESTIONABLE", "PROBABLE", "AVAILABLE"}


def value(x):
    n = number(x)
    return n if n is not None and math.isfinite(n) else None


def starter_value(x):
    s = str(x).strip().lower()
    return 1. if s in {"true", "1", "yes"} else 0. if s in {"false", "0", "no"} else None


def load_full_logs(path):
    required = set(LOG_COLUMNS) | {"fga", "fta"}
    frame = pd.read_csv(path, usecols=lambda c: c in required | {"threes_att"},
                        dtype={"player_id": str, "game_id": str}, low_memory=False)
    if not required <= set(frame):
        raise ValueError("Missing required player-log columns")
    # 3PA is optional across archive schemas. Missing tracking must never be zero.
    if "threes_att" not in frame:
        frame["threes_att"] = None
    frame["game_date"] = pd.to_datetime(frame["game_date"], errors="coerce")
    frame["actual_minutes"] = pd.to_numeric(frame["actual_minutes"], errors="coerce")
    frame["starter_observed"] = frame["starter"].map(starter_value)
    # Preserve missing starter values for the descriptive metrics; the unchanged
    # profile builder uses its original boolean convention for baseline profiles.
    frame["starter"] = frame["starter_observed"].eq(1.)
    frame["key"] = frame["player"].map(norm)
    return frame[frame.game_date.notna() & frame.actual_minutes.gt(0)].copy()


class PairProfiles:
    """Reuse the frozen R1 history and stint criteria; add support diagnostics."""

    def __init__(self, logs, day):
        self.history = RotationHistory(logs, day)
        d = pd.Timestamp(day)
        prior = logs[(logs.game_date < d) & (logs.game_date >= d-pd.Timedelta(days=120))].copy()
        prior["_id"] = prior.player_id.map(pid)
        by_id = {i:g for i,g in prior.dropna(subset=["_id"]).groupby("_id")}
        self.observations = {}
        self.names = {}
        for r in prior.to_dict("records"):
            i = pid(r["player_id"])
            if not i:
                continue
            k = (r["team"], r["game_id"], i)
            self.observations[k] = r if k not in self.observations else None
        for ident, (team, start) in self.history.stint.items():
            # Names are only labels; grouping/joining is by stable ID.
            g = by_id[ident]
            candidates = g[(g.team == team) & (g.game_date >= start)]
            keys = set(candidates.key)
            if len(keys) == 1 and self.history.correct_identity(next(iter(keys)), ident, team):
                self.names[ident] = str(candidates.sort_values("game_date").iloc[-1].player)

    def cohorts(self, team, donor, recipient):
        h = self.history
        ds, rs = h.stint.get(donor), h.stint.get(recipient)
        if donor == recipient or ds is None or rs is None or ds[0] != team or rs[0] != team:
            return None
        if donor not in self.names or recipient not in self.names:
            return None
        start = max(ds[1], rs[1])
        games = h.games.get(team, [])
        # Classify by the immediately preceding recorded team game, not the
        # preceding game in which the recipient happened to play. Invalid games
        # cannot prove a transition. Do not reach outside the pair's team stint.
        team_games, played = Counter(), defaultdict(list)
        for j in range(max(0, len(games)-LOOKBACK_GAMES), len(games)):
            dt, gid, dur, vals = games[j]
            if dur != 240 or dt < start:
                continue
            if donor in vals:
                group = "with"
            elif j == 0 or games[j-1][2] is None or games[j-1][0] < start:
                group = "without_unknown_previous"
            elif donor in games[j-1][3]:
                group = "without_first_observed"
            else:
                group = "without_continuing"
            team_games[group] += 1
            if group != "with":
                team_games["without_all"] += 1
            if recipient in vals:
                row = self.observations.get((team, gid, recipient))
                if row is None:
                    raise ValueError("Valid history game has missing or ambiguous recipient observation")
                played[group].append(row)
                if group != "with":
                    played["without_all"].append(row)
        return team_games, played

    @staticmethod
    def stat(row, field):
        if field == "starter_rate":
            n = value(row.get("starter_observed"))
            return n if n in {0.,1.} else None
        if field == "pra":
            counts = [value(row.get(k)) for k in ("pts","reb","ast")]
            return sum(counts) if all(n is not None and n >= 0 for n in counts) else None
        key = {"minutes": "actual_minutes", "usage_share": "usage_actual"}.get(field, field)
        n = value(row.get(key))
        if n is None or n < 0 or (field == "usage_share" and n > 1):
            return None
        return n

    @classmethod
    def contrast(cls, yes, no, field):
        def valid(rows):
            vals = []
            for r in rows:
                n, m = cls.stat(r, field), cls.stat(r, "minutes")
                if n is not None and m is not None and m > 0:
                    vals.append((n, m))
            return vals
        a,b = valid(yes),valid(no)
        out = {"with_n": len(a), "without_n": len(b),
               "status": "SUPPORTED" if len(a)>=MIN_WITH and len(b)>=MIN_WITHOUT else "INSUFFICIENT_SAMPLE"}
        if out["status"] != "SUPPORTED":
            return out
        av,bv = sum(x for x,_ in a)/len(a),sum(x for x,_ in b)/len(b)
        out.update(with_mean=av, without_mean=bv, difference=bv-av)
        if field == "minutes":
            support = min(len(a),len(b))
            out["shrunken_difference"] = (bv-av)*support/(support+SHRINK)
        if field in COUNT_STATS:
            # Use exposure-weighted per-36 rates with the same valid observations,
            # avoiding a large influence from one very short stint.
            ar=36*sum(x for x,_ in a)/sum(m for _,m in a)
            br=36*sum(x for x,_ in b)/sum(m for _,m in b)
            out.update(with_per36=ar, without_per36=br, per36_difference=br-ar)
        return out

    def recent_opportunity_rates(self, team, ident):
        """Last N valid played box observations within current team stint.

        Use the same rows for each window; missing stat values are not skipped
        or filled. Overtime exposure is valid for a per-minute rate.
        """
        stint = self.history.stint.get(ident)
        if not stint or stint[0] != team or ident not in self.names:
            return None
        rows = []
        for dt, gid, duration, vals in self.history.games.get(team, []):
            if dt < stint[1] or duration is None or vals.get(ident, 0) <= 0:
                continue
            row = self.observations.get((team, gid, ident))
            if row is None:
                raise ValueError("Valid game has missing/ambiguous recipient observation")
            rows.append(row)
        result = {}
        for n in RATE_WINDOWS:
            window = rows[-n:]
            exposure = sum(float(r["actual_minutes"]) for r in window)
            counts = {}
            for field in OPPORTUNITY_FIELDS:
                vals = [self.stat(r, field) for r in window]
                # 3PA cannot exceed total shot attempts; do not use impossible
                # attempt observations for either related rate.
                if field in {"fga", "threes_att"}:
                    for i, r in enumerate(window):
                        total, three = self.stat(r,"fga"), self.stat(r,"threes_att")
                        if total is not None and three is not None and three > total:
                            vals[i] = None
                counts[field] = (36*sum(vals)/exposure
                                 if len(window)==n and exposure>0 and None not in vals else None)
            result[str(n)] = {"n":len(window), "minutes":exposure,
                              "last_game_date":str(window[-1]["game_date"].date()) if window else None,
                              "per36":counts}
        return result

    def pair(self, team, donor, recipient):
        result = self.cohorts(team, donor, recipient)
        if result is None:
            return None
        team_games, played = result
        yes=played["with"]
        contrasts={}
        for group in ("without_all", "without_first_observed", "without_continuing"):
            no=played[group]
            contrasts[group]={
                "with_team_games": team_games["with"], "without_team_games": team_games[group],
                "with_positive_appearance_n":len(yes), "without_positive_appearance_n":len(no),
                "with_participation":len(yes)/team_games["with"] if team_games["with"] else None,
                "without_participation":len(no)/team_games[group] if team_games[group] else None,
                "metrics": {k:self.contrast(yes,no,k) for k in FIELDS}}
        return {"team":team, "donor_id":donor,"donor":self.names[donor],
                "recipient_id":recipient,"recipient":self.names[recipient],
                "unknown_previous_without_team_games":team_games["without_unknown_previous"],
                "contrasts":contrasts}


def archived_snapshot(path, day, generated):
    m=re.fullmatch(r"injuries_(\d{8}T\d{6}Z)(?:_\d+)?\.csv\.gz", path.name)
    if not m:
        raise ValueError("Require immutable injury archive filename")
    bound=datetime.strptime(m.group(1),"%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)+timedelta(seconds=1)
    if bound>generated:
        raise ValueError("Injury capture after forecast cutoff")
    with gzip.open(path,"rt",encoding="utf-8") as f:
        header=next(csv.reader(f),[])
        if not header or len(header)!=len(set(header)):
            raise ValueError("Missing or duplicate injury archive headers")
        f.seek(0)
        frame=pd.read_csv(f,dtype=str,keep_default_na=False)
    required={"game_date","team","player","player_id","severity","is_out","scraped_at","source"}
    if not required<=set(frame):
        raise ValueError("Missing injury archive columns")
    if any(str(r.game_date)!=str(day) or stamp(r.scraped_at) is None
           or stamp(r.scraped_at)>bound or not r.source.strip() for r in frame.itertuples()):
        raise ValueError("Injury archive date, source or timestamp inconsistent")
    frame["key"]=frame.player.map(norm)
    # A contradictory status in a listed row is treated as a conflict. Retain
    # existing status resolver's ID/name/team and duplicate-status safeguards.
    def safe_status(r):
        sev=r.severity.upper().strip()
        flag=r.is_out.lower().strip()
        if sev not in SEVERITIES or (flag and flag not in {"true","false","1","0"}) or (
            flag and (flag in {"true","1"}) != (sev=="OUT")):
            return "CONFLICT"
        return sev
    frame["severity"]=frame.apply(safe_status,axis=1) if not frame.empty else frame.severity
    return frame,bound


def slate_scope(forecast):
    day=date.fromisoformat(forecast["date"])
    generated=stamp(forecast["generated"])
    if generated is None or generated.astimezone(ET).date()!=day:
        raise ValueError("Forecast cutoff must be on Eastern slate date")
    teams=set()
    for game in forecast["games"]:
        if not pretip(forecast["generated"],game.get("tip")):
            continue
        a,b=(TEAM_ALIASES.get(game[s]["name"]) for s in ("away","home"))
        if not a or not b or a==b or a in teams or b in teams:
            raise ValueError("Invalid or duplicate pre-tip matchup")
        teams.update((a,b))
    if not teams:
        raise ValueError("No pre-tip games in saved forecast")
    return day,generated,teams


def daily_profiles(logs, forecast, injury_path, *, include_rates=False):
    day,generated,teams=slate_scope(forecast)
    snapshot,bound=archived_snapshot(injury_path,day,generated)
    features=PairProfiles(logs,day)
    profiles=prior_profiles(logs,day)
    ids=identities_for(profiles,features.history)
    status=statuses(snapshot,ids,day,bound)
    h=features.history
    donors=[]
    for key,(donor,team,base) in sorted(ids.items()):
        if team not in teams or status.get(key)!="OUT":
            continue
        recent=h.games.get(team,[])[-PARTICIPATION_GAMES:]
        valid=[g for g in recent if g[2] is not None]
        last=recent[-1] if recent else None
        if not last or last[2] is None or len(valid)<8 or donor not in features.names:
            donors.append({"team":team,"donor_id":donor,"donor":features.names.get(donor,key),
                           "status":"INSUFFICIENT_RECENT_HISTORY","pairs":[]})
            continue
        # Report long absences too, but identify them separately, never donate.
        label="NEW_OUT_PROXY" if donor in last[3] and base>=6 else "NOT_NEW_ELIGIBLE_DONOR"
        pair_rows=[]
        for rk,(rec,t,_) in sorted(ids.items()):
            if t!=team or rec==donor or not any(rec in g[3] for g in valid):
                continue
            p=features.pair(team,donor,rec)
            if p:
                p["recipient_report_status"]=status.get(rk,"UNLISTED_UNKNOWN")
                pair_rows.append(p)
        def rank(p):
            m=p["contrasts"]["without_all"]["metrics"]["minutes"]
            return (m["status"]!="SUPPORTED",-m.get("shrunken_difference",0),p["recipient"])
        donors.append({"team":team,"donor_id":donor,"donor":features.names.get(donor,key),
                       "historical_profile_minutes":base,"status":label,"pairs":sorted(pair_rows,key=rank)})
    pairs=[p for d in donors for p in d["pairs"]]
    support={g:sum(p["contrasts"][g]["metrics"]["minutes"]["status"]=="SUPPORTED" for p in pairs)
             for g in ("without_all","without_first_observed","without_continuing")}
    new_pairs=[p for d in donors if d["status"]=="NEW_OUT_PROXY" for p in d["pairs"]]
    new_support={g:sum(p["contrasts"][g]["metrics"]["minutes"]["status"]=="SUPPORTED" for p in new_pairs)
                 for g in support}
    result = {"schema":"rotation_pair_profiles_v1","mode":"OFFLINE_DESCRIPTIVE_ONLY","date":str(day),
            "forecast_generated":generated.isoformat(),"archive_capture_upper_bound":bound.isoformat(),
            "slate_teams":sorted(teams),"injury_rows":len(snapshot),
            "unresolved_report_rows":int((~snapshot.key.isin(ids)).sum()),
            "status_conflicts":sum(s=="CONFLICT" for s in status.values()),
            "donor_status_counts":dict(Counter(d["status"] for d in donors)),
            "pair_count":len(pairs),"supported_minutes_pairs":support,
            "new_out_pair_count":len(new_pairs),"new_out_supported_minutes_pairs":new_support,
            "minimum_support":{"with":MIN_WITH,"without":MIN_WITHOUT},
            "membership_verified":False,"availability_verified":False,"model_override":False,
            "donors":donors}
    if include_rates:
        rates = []
        for key,(ident,team,_) in sorted(ids.items()):
            if team not in teams:
                continue
            windows = features.recent_opportunity_rates(team,ident)
            if windows is not None:
                rates.append({"player_id":ident,"player":features.names[ident],"team":team,
                              "windows":windows})
        result["recent_opportunity_rates"] = {"schema":"prior_rate_windows_v1",
                                             "windows":list(RATE_WINDOWS),
                                             "fields":list(OPPORTUNITY_FIELDS),
                                             "players":rates}
    return result


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--logs",type=Path,required=True)
    p.add_argument("--forecast",type=Path,required=True)
    p.add_argument("--injury-snapshot",type=Path,required=True)
    p.add_argument("--opportunity-rates",action="store_true",help="Also report descriptive prior-only per-36 rate windows")
    a=p.parse_args()
    try:
        report=daily_profiles(load_full_logs(a.logs),json.loads(a.forecast.read_bytes()),a.injury_snapshot,include_rates=a.opportunity_rates)
        report["input_sha256"]={"logs":sha(a.logs),"forecast":sha(a.forecast),"injury_snapshot":sha(a.injury_snapshot)}
    except (OSError,ValueError,KeyError,TypeError) as e:
        p.exit(2,f"Rotation pair profile rejected: {e}\n")
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
