"""Offline rotation intelligence: team-game co-absence proxy, never actual substitutions.

R0 uses a conservative inferred budget; R1 changes only recipient weights using
prior same-team box scores. No collectors, model changes, or published forecasts.
See research/ROTATION_INTELLIGENCE.md for frozen protocol.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from minutes_calibration import norm, number, stamp
from minutes_structural_study import (
    MODELS, date_bootstrap, evaluate_date, list_snapshots, load_logs, load_snapshot,
    metrics, prior_profiles,
)
from teams import TEAM_ABBR

DISCOVERY_END = date(2026, 12, 29)
PROSPECTIVE_FROM = date(2026, 12, 31)
LOOKBACK_GAMES = 30
PARTICIPATION_GAMES = 10
MIN_WITH, MIN_WITHOUT = 5, 3
SHRINK = 5.0
MAX_RECIPIENT_MINUTES = 40.0
DONOR_FRACTION = 0.25
MODELS_R = (*MODELS, "R0", "R1")


def pid(value):
    """Canonicalize ESPN numeric ID without accepting missing/fractional IDs."""
    s = str(value).strip()
    if s.endswith('.0'):
        s = s[:-2]
    return s if s.isdigit() and int(s) > 0 else None


class RotationHistory:
    """Strict pre-slate, stable-ID team-game history, bounded to current team stints."""

    def __init__(self, logs, day):
        d = pd.Timestamp(day)
        p = logs.loc[(logs.game_date < d) & (logs.game_date >= d - pd.Timedelta(days=120)),
                     ['game_id', 'game_date', 'team', 'player_id', 'key', 'actual_minutes']].copy()
        p['id'] = p.player_id.map(pid)
        self.names = {k: set(g.id.dropna()) for k, g in p.groupby('key')}
        self.stint = {}
        for ident, g in p.dropna(subset=['id']).groupby('id'):
            g = g.sort_values(['game_date', 'game_id'])
            latest = g.iloc[-1]['team']
            if g.loc[g.game_date == g.game_date.max(), 'team'].nunique() != 1:
                continue
            other = g.loc[g.team != latest, 'game_date']
            start = g.loc[(g.team == latest) & (g.game_date > other.max() if len(other) else True), 'game_date'].min()
            if pd.notna(start):
                self.stint[ident] = (latest, start)
        self.games = defaultdict(list)
        for (team, gid), g in p.groupby(['team', 'game_id']):
            vals = pd.to_numeric(g.actual_minutes, errors='coerce')
            total = float(vals.sum())
            # ESPN may round individual minutes. Reject incomplete/duplicate sides.
            duration = next((240 + 25 * j for j in range(6) if abs(total - (240 + 25 * j)) <= 4), None)
            valid = (duration is not None and g.game_date.nunique() == 1 and len(g) >= 5
                     and g.id.notna().all() and not g.id.duplicated().any()
                     and vals.notna().all() and vals.between(0, 48 + 5 * ((duration-240)//25)).all())
            self.games[team].append((g.game_date.min(), gid, duration if valid else None,
                                     dict(zip(g.id, vals)) if valid else {}))
        for team, games in self.games.items():
            days = Counter(g[0] for g in games)
            self.games[team] = sorted([(dt, gid, dur if days[dt] == 1 else None,
                                        vals if days[dt] == 1 else {}) for dt, gid, dur, vals in games],
                                      key=lambda g: (g[0], str(g[1])))

    def correct_identity(self, key, ident, team):
        return self.names.get(key) == {ident} and self.stint.get(ident, (None,))[0] == team

    def pair(self, team, donor, recipient):
        """Conditional mean minutes contrast, not causal injury or substitution effect."""
        ds, rs = self.stint.get(donor), self.stint.get(recipient)
        if donor == recipient or ds is None or rs is None or ds[0] != team or rs[0] != team:
            return None
        start = max(ds[1], rs[1])
        yes, no = [], []
        for dt, _, duration, vals in self.games[team][-LOOKBACK_GAMES:]:
            if duration != 240 or dt < start or recipient not in vals:
                continue
            (yes if donor in vals else no).append(vals[recipient])
        if len(yes) < MIN_WITH or len(no) < MIN_WITHOUT:
            return None
        raw = sum(no)/len(no) - sum(yes)/len(yes)
        support = min(len(yes), len(no))
        return {'with_n': len(yes), 'without_n': len(no), 'raw_lift': raw,
                'lift': raw * support / (support + SHRINK)}


def waterfill(budget, weights, caps):
    """Order-independent capped proportional allocation; preserve any unfilled room."""
    allocated = {k: 0.0 for k in sorted(weights)}
    remaining = max(0., budget)
    while remaining > 1e-9:
        active = [k for k in allocated if weights[k] > 0 and caps[k] - allocated[k] > 1e-9]
        denom = sum(weights[k] for k in active)
        if denom <= 0:
            break
        share = {k: min(caps[k]-allocated[k], remaining*weights[k]/denom) for k in active}
        spent = sum(share.values())
        if spent <= 1e-9:
            break
        for k, x in share.items():
            allocated[k] += x
        remaining -= spent
    return allocated


def snapshot_bound(taken, path):
    # Archive filenames truncate microseconds. The next second is a conservative bound.
    return taken + timedelta(seconds=1) if path.name.endswith(".csv.gz") else taken


def statuses(snapshot, identities, day, taken):
    """Resolve dated report names to unique prior team IDs; conflicts cannot donate/receive."""
    out = defaultdict(set)
    for r in snapshot.to_dict('records'):
        key = r.get('key') or norm(r.get('player'))
        if key not in identities:
            continue
        ident, team, _ = identities[key]
        raw_id = r.get('player_id')
        reported_id = pid(raw_id)
        raw_id_known = pd.notna(raw_id) and bool(str(raw_id).strip())
        raw_team = r.get('team')
        team_known = pd.notna(raw_team) and bool(str(raw_team).strip())
        reported_at = stamp(r.get('scraped_at'))
        if (str(r.get('game_date')) != str(day) or reported_at is None or reported_at > taken
            or (raw_id_known and reported_id != ident)
            or (team_known and norm(raw_team) not in {norm(team), norm(TEAM_ABBR.get(team, ''))})):
            out[key].add('CONFLICT')
        else:
            out[key].add(str(r.get('severity', '')).upper())
    return {k: next(iter(v)) if len(v) == 1 else 'CONFLICT' for k, v in out.items()}


def identities_for(profiles, history):
    result = {}
    for _, r in profiles.loc[~profiles.key.duplicated(keep=False)].iterrows():
        ident, base, team = pid(r.player_id), number(r.projected_minutes), r.team
        if ident and base is not None and 0 <= base <= 42 and history.correct_identity(r.key, ident, team):
            result[r.key] = (ident, team, base)
    counts = Counter(i for i,_,_ in result.values())
    return {k:v for k,v in result.items() if counts[v[0]] == 1}


def team_state(team, identities, history, status):
    """Both candidate arms share donors, inferred gap, eligibility and cap."""
    recent = history.games.get(team, [])[-PARTICIPATION_GAMES:]
    valid = [g for g in recent if g[2] is not None]
    summary = {'team': team, 'status': 'INSUFFICIENT_HISTORY', 'donors': 0, 'pairs': 0,
               'receivers': 0, 'budget': 0., 'R0_allocated': 0., 'R1_allocated': 0.}
    if len(valid) < 8 or recent[-1][2] is None:
        return {}, {}, summary
    last = recent[-1][3]
    pool = {k: (i, b) for k, (i, t, b) in identities.items() if t == team
            and any(i in g[3] for g in valid)}
    donors = {k: (i,b) for k,(i,b) in pool.items() if status.get(k) == 'OUT' and i in last and b >= 6}
    part = {k: (1. if i in last else sum(i in g[3] for g in valid) / len(valid)) for k,(i,b) in pool.items()}
    # Incomplete current roster, so only an inferred rotation budget, never a forced total.
    before = sum(part[k]*b for k,(_,b) in pool.items() if status.get(k) != 'OUT')
    summary.update(donors=len(donors), inferred_minutes=before, inferred_gap=max(0.,240.-before))
    if len(pool) < 8 or not set(last).issubset({i for i,_ in pool.values()}):
        return {}, {}, summary
    if not donors:
        summary['status'] = 'NO_NEW_OUT_DONOR'
        return {}, {}, summary
    eligible = {k:(i,b) for k,(i,b) in pool.items() if status.get(k,'UNLISTED') in {'UNLISTED','AVAILABLE','PROBABLE'}
                and b < MAX_RECIPIENT_MINUTES}
    caps = {k: MAX_RECIPIENT_MINUTES-b for k,(_,b) in eligible.items()}
    w0 = {k: part[k]*caps[k] for k in eligible}
    donor_sum = sum(b for _,b in donors.values())
    budget = min(max(0.,240.-before), DONOR_FRACTION*donor_sum)
    w1, supported, evidence = {}, set(), []
    for k,(i,b) in eligible.items():
        effect = 0.
        for dk,(di,db) in donors.items():
            pair = history.pair(team, di, i)
            if pair:
                supported.add(k)
                evidence.append(dict(pair, donor=dk, recipient=k))
                effect += db/donor_sum * pair['lift']
        w1[k] = w0[k] * max(.5, min(2., 1.+effect/4.))
    a0, a1 = waterfill(budget,w0,caps), waterfill(budget,w1,caps)
    summary.update(status='OK', budget=budget, pairs=len(evidence), receivers=len(eligible),
                   supported_receivers=len(supported), changed_receivers=sum(abs(a0[k]-a1[k])>1e-9 for k in a0),
                   R0_allocated=sum(a0.values()), R1_allocated=sum(a1.values()),
                   evidence=evidence)
    return a0, a1, summary


def group_report(rows):
    return {'n':len(rows), 'metrics':{m:metrics(rows,m) for m in MODELS_R},
            'R1_comparisons':{m:date_bootstrap(rows,'R1',m) for m in ('M0','M1','M2','M3','M5','M5b','M5c','R0')}}


def grade_identity_matches(identity, box, team):
    # Full team names, not provider-specific abbreviations (GS vs GSW, NY vs NYK).
    return bool(identity and len(box) == 1 and pid(box[0].get('player_id')) == identity[0]
                and norm(str(box[0].get('team_location', '')) + ' ' + str(box[0].get('team_name', ''))) == norm(team))


def analyze_day(day, root, logs):
    cov, prop, full = evaluate_date(day, root, logs)
    cov.pop('m5c_budget', None)
    if not prop and not full:
        return cov, [], [], []
    profiles = prior_profiles(logs, day)
    history = RotationHistory(logs, day)
    identities = identities_for(profiles,history)
    snapshots = {t.isoformat():(t,p) for t,p in list_snapshots(root,day.isoformat())}
    states, excludes = {}, Counter()
    boxes = defaultdict(list)
    with (root/'data/raw'/f'result_player_box_{day}.csv').open(newline='',encoding='utf-8') as f:
        for b in csv.DictReader(f):
            boxes[norm(b['player_name'])].append(b)
    def attach(rows, full_rotation=False):
        output = []
        for r in rows:
            key, team, ts = r['player'], r['team'], r['snapshot_utc']
            identity = identities.get(key)
            box = boxes.get(key,[])
            if not grade_identity_matches(identity,box,team):
                excludes['IDENTITY_OR_TEAM_MISMATCH'] += 1
                continue
            taken,path = snapshots[ts]
            bound = snapshot_bound(taken,path)
            forecast = stamp(r.get("forecast_utc"))
            if forecast is None or bound > forecast:
                excludes["SNAPSHOT_PRECISION_AFTER_FORECAST"] += 1
                continue
            sk = (ts,team)
            if sk not in states:
                states[sk] = team_state(team, identities, history,
                                        statuses(load_snapshot(path),identities,day,bound))
            a,b,meta = states[sk]
            x = dict(r)
            if full_rotation:
                x['M1'] = x['M1r']
            headroom = max(0., MAX_RECIPIENT_MINUTES-x['M0'])
            x.update(R0=x['M0']+min(headroom,a.get(key,0.)), R1=x['M0']+min(headroom,b.get(key,0.)),
                     learned_signal=abs(min(headroom,a.get(key,0.))-min(headroom,b.get(key,0.)))>1e-9,
                     state_status=meta['status'], active_budget=meta['budget']>0)
            output.append(x)
        return output
    prop, full = attach(prop), attach(full, True)
    cov['rotation_excluded'] = dict(excludes)
    cov['rotation_prop_rows'] = len(prop)
    cov['rotation_full_rows'] = len(full)
    return cov,prop,full,[dict(s[2],snapshot_utc=k[0],date=day.isoformat()) for k,s in states.items()]


def run(start,end,root=Path('.')):
    if end<start or (end-start).days>119:
        raise ValueError('Require ordered range of at most 120 days')
    if end<=DISCOVERY_END and start>=date(2026,12,12):
        period='EXPLORATORY'
    elif start>=PROSPECTIVE_FROM:
        period='POST_FREEZE_REPLAY_NOT_LIVE'
    else:
        raise ValueError('Use Dec 12–29 discovery dates or Dec 31+ post-freeze dates separately')
    logs=load_logs(root)
    cov,prop,full,states=[],[],[],[]
    for offset in range((end-start).days+1):
        c,p,f,s=analyze_day(start+timedelta(days=offset),root,logs)
        cov.append(c); prop.extend(p); full.extend(f); states.extend(s)
    def reports(rows):
        reg=[r for r in rows if not r['overtime']]
        return {k:group_report(g) for k,g in {'regulation_all':reg,
               'regulation_active_budget':[r for r in reg if r['active_budget']],
               'regulation_changed_weights':[r for r in reg if r['learned_signal']],
               'regulation_starter':[r for r in reg if r['role']=='STARTER'],
               'regulation_bench_mixed':[r for r in reg if r['role'] in {'BENCH','MIXED'}],
               'overtime':[r for r in rows if r['overtime']]}.items()}
    return {'policy':'OFFLINE_BOX_SCORE_ROTATION_PROXY_V1','period':period,'eligible':False,'start':str(start),'end':str(end),
            'coverage':cov,'team_state_counts':dict(Counter(s['status'] for s in states)),
            'states_with_budget':sum(s['budget']>0 for s in states),'states_with_pair_signal':sum(s['pairs']>0 and s['budget']>0 for s in states),
            'states_with_changed_allocation':sum(s.get('changed_receivers',0)>0 for s in states),
            'prop_players':reports(prop),'full_played_rotation':reports(full),'team_states':states,
            'limitations':['Historical nonappearance is not verified injury or direct substitution.','Conditional on playing; unknown roster slots and future participation are not inferred.',
                           'Historical records may contain later corrections; only pre-slate dates used.', 'No production or automatic promotion authority.']}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--start',type=date.fromisoformat,required=True)
    p.add_argument('--end',type=date.fromisoformat,required=True)
    p.add_argument('--root',type=Path,default=Path('.'))
    a=p.parse_args()
    print(json.dumps(run(a.start,a.end,a.root),indent=2,allow_nan=False,default=str))


if __name__=='__main__':
    main()
