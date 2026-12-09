# Experiment: structural minutes challengers M3, M5-lite, M5b and M5c (research only)

- **Owner / version / preregistration date:** repository owner; v0.1; frozen December 8, 2026.
- **Hypothesis and rationale:** V1 injury redistribution over-projects. Two archived diagnostics
  (Oct 27–Dec 7) found about a third of V1's boost is realised, and that a minority of vacated
  minutes fit inside a 240-minute team budget. Absences older than the team's previous game are
  already reflected in teammates' 5/10-game baselines.
- **Models (identical matched rows):**
  - M0 archived baseline; M1 archived V1; M2 baseline + 0.25 × V1 delta
    ([minutes V2 study](MINUTES_V2_STUDY.md), protocol unchanged).
  - **M3** — V1's own redistribution code, unchanged, except an OUT player donates minutes only if
    he played his team's previous game. Other OUT players are still zeroed but donate nothing.
  - **M5-lite** — pool = the team's recent-rotation players (last game within 14 days) with a
    prior baseline and not listed OUT, props or not. Expected team minutes =
    Σ baseline × participation in the team's last 10 games. Room = max(0, 240 − expected).
    Room is shared in proportion to participation × (40 − baseline), capped at that headroom.
    Never subtracts minutes. QUESTIONABLE/DOUBTFUL players stay in the pool.
  - **M5b** (added Dec 9, 2026) — M5-lite, except a pool player who played his team's previous
    game counts as fully active (participation 1) in both the expected-minutes sum and the
    allocation weights. Everyone else keeps the last-10-game participation rate.
  - **M5c — true rotation allocation** (added Dec 9, 2026). Allocates the whole 240-minute
    budget in both directions. Rotation = the team's players with a baseline, not OUT, who played
    at least one of the team's last 10 games (a team-game window, not 14 calendar days).
    Availability p is as in M5b. Gap = 240 − Σ p × baseline. Every change, up or down, is
    weighted by p × (40 − baseline), so low-minute players absorb most of it and starters little.
    A positive gap is filled in full, capped at headroom. For a negative gap only 30% of the
    excess is removed (`OVER_BUDGET_DAMPING`), capped so nobody goes below zero.
- **Discovery period (excluded from confirmation):** Oct 27–Dec 9, 2026. The designs were chosen
  after seeing the Oct 27–Dec 7 diagnostics.
- **Prospective start:** **Dec 10, 2026** for M3 and M5-lite; **Dec 11, 2026** for M5b, which
  was designed after M3/M5 were frozen and with hindsight diagnostics on the discovery dates;
  **Dec 12, 2026** for M5c, frozen when its PR is merged (if that is after Dec 11, its start
  moves to the day after the merge). Each model is reported prospectively only from its own
  start. M0–M5b are unchanged by M5c (their retrospective numbers reproduce exactly). No tuning on prospective dates. M2's own
  Dec 9 protocol is unchanged.
- **Data provenance / leakage rules:**
  - Baselines and profiles are rebuilt with V1's `build_profiles` from box scores dated before the
    slate only. Team history and participation are also prior-only.
  - Pregame OUT lists come only from archived injury snapshots: every scrape in
    `data/raw/injury_snapshots/<date>/` (timed by write time, from PR #37) plus the daily
    `data/raw/injuries_<date>.csv` (timed by its `scraped_at`). Each row uses the latest snapshot
    taken at or before its archived prediction time (prop sample) or the game's latest pre-tip
    prediction (full rotation). Rows with none are excluded and counted as
    `SNAPSHOT_AFTER_PREDICTION`.
    Actual postgame participation is never used for availability.
  - Overtime games (team box minutes > 242) are graded separately.
- **Metrics:** MAE, RMSE, signed bias, within 3 and within 5 minutes. Paired date-block bootstrap
  of the MAE difference against M0 and M1 (2,000 draws, seed 20261210). Groups: starters,
  bench/mixed, deep reserves (baseline < 15), teams with a newly absent player, teams with only
  prolonged absences, teams with no listed absence. Secondary evaluation over every player who
  played (props or not), using reconstructed baselines.
- **Review gate (not automatic promotion):** at least 14 graded prospective dates and 500 eligible
  prop rows; improvement against both M0 and M1 with date-block intervals excluding zero; no
  material bias worsening in any role group; downstream prop validation before any live proposal.
- **Code / output paths:** `minutes_structural_study.py`,
  `tests/test_minutes_structural_study.py`. JSON to stdout only; nothing is written.
- **Status:** proposed (not qualified, not promoted).

## Retrospective evidence (exploratory, Oct 27–Dec 7)

Coverage: 21 graded dates. 581 prop rows were usable and 1,220 were excluded because the only
snapshot for the date was taken after their prediction. The usable rows are mostly later tip-offs.
13 overtime rows were reported separately. Reconstruction fidelity on usable rows: baseline
mean absolute difference 0.04 min. V1 delta difference 0.36 min (mean boost 2.48 rebuilt vs 2.14
archived; archived V1 may have used an earlier injury snapshot).

Primary, prop rows in regulation games (n = 568). Error in minutes (bias in brackets); difference
vs M0 with 95% date-block interval:

| Model | MAE (bias) | vs M0 | vs M1 |
|---|---|---|---|
| M0 | 4.338 (−0.72) | — | — |
| M1 | 4.465 (+1.35) | +0.127 [−0.07, +0.36] | — |
| M2 | 4.187 (−0.20) | −0.151 [−0.24, −0.07] | −0.277 [−0.49, −0.10] |
| M3 | 4.205 (+0.43) | −0.133 [−0.29, +0.03] | −0.259 [−0.46, −0.09] |
| M5-lite | 4.164 (+0.71) | −0.174 [−0.38, +0.01] | −0.301 [−0.53, −0.12] |
| M5b | 4.155 (−0.24) | −0.183 [−0.36, −0.06] | −0.310 [−0.57, −0.10] |

Secondary, every player who played (n = 927): M0 4.652 (−0.23), M1 4.938 (+1.87),
M2 4.540 (+0.29), M3 4.604 (+0.81), M5-lite 4.664 (+1.45), M5b 4.490 (+0.39). M5-lite
over-projects bench players (+2.13) and adds a little on teams with no listed absence; M5b's
bench bias is +0.78 and it leaves no-absence teams unchanged. Against M0 on all players M5b is
−0.163 [−0.31, −0.05]; on teams with a new absence −0.404 [−0.75, −0.12].

Reading: all challengers beat V1. M2 and M5b are separated from the baseline. M3 equals M0 when
every absence is prolonged, by construction.

Why M5-lite over-projects (hindsight diagnostic, 85 team-games with a usable snapshot; this
corrects an earlier guess that players outside the pool were the main cause). After a new
absence, M5-lite's expected team minutes averaged 199 (room 41), but the baselines of pool
players who actually played summed to 220. Those players gained 15 minutes and players outside
the pool 5, so the real room was about 20. Participation over the last 10 team games
understates the chance of playing for regulars who missed earlier games, e.g. through an injury
they have returned from. Counting previous-game players as active (M5b) gives expected 225 and
room 18 after new absences, about 1 with only prolonged absences and 0 with none. M5b was chosen
with this hindsight on the same dates, so its retrospective numbers are optimistic; only
prospective evidence from Dec 11 counts.

## M5c development (Dec 9, exploratory)

Three versions were run on the same Oct 27–Dec 7 rows. Only the last one is kept.

1. **As first specified:** symmetric two-sided allocation. When the team was over budget,
   every rotation player was scaled by 240 / expected. **Failed:** prop MAE 4.510 (bias −1.57),
   +0.172 vs M0. Starters were worst at +0.51 [+0.29, +0.74].
2. **Diagnostic** (`research/minutes_budget_gap_check.py`, hindsight). The baselines of the
   pool players who actually played sum to 239.6 on average, so baselines are well calibrated.
   But Σ p ≈ 12 while 11 play, so expected averages 252 and 71% of team-games look over budget.
   Over 576 team-games, real slack is 0.92 × a positive gap (corr 0.66), but only 0.28 × a
   negative one (corr 0.29). A shortfall is real room; most of an excess is a rotation player who
   unexpectedly sits, not the others playing less. With 30% damping and the cut weighted by
   p × baseline, M5c was 4.196: still worse than M5b (+0.04). Against M5b it helped bench
   players by 0.05 and hurt starters by 0.09; both ranges excluded zero.
3. **Kept:** 30% damping, with cuts and adds using the same elasticity weight
   p × (40 − baseline).

The damping constant (from alternate dates) and the weighting were both chosen with this
hindsight on the same rows. The retrospective numbers below are therefore in-sample and
optimistic.

| Kept M5c, Oct 27–Dec 7 | MAE (bias) | vs M0 | vs M1 | vs M5b |
|---|---|---|---|---|
| Prop rows, regulation (n = 568) | 4.149 (−0.45) | −0.189 [−0.36, −0.07] | −0.316 [−0.59, −0.10] | −0.006 [−0.03, +0.02] |
| Every player who played (n = 927) | 4.460 (+0.12) | −0.193 [−0.34, −0.08] | −0.479 [−0.69, −0.27] | −0.030 [−0.06, −0.00] |

By role, all players: starters 4.013 (−0.34) vs M5b 3.994 (−0.16); bench/mixed 4.779 (+0.46)
vs 4.843 (+0.78); deep reserves 4.918 (+0.03) vs 4.967 (+0.37). M5c gives back about 0.02 on
starters for about 0.06 on bench players and removes most of M5b's positive bias on reserves.
Unlike M5b, it also changes teams with no listed absence (all players 4.217 vs 4.315).

Reading: M5c is essentially tied with M5b on prop rows and slightly ahead on all players, with
less bias. That is a small in-sample edge, not evidence. If frozen, the prospective comparison
that matters is M5c vs M5b, not only vs M0.

## Known limitations
- Retrospective dates have one injury snapshot each, so most early-game rows are unusable. From the
  date the snapshot archive (PR #37) is live, each forecast can use the report published just before it.
- M3 and M5 deltas come from reconstructed profiles; M0, M1 and M2 are archived values.
- M5c's over-budget cut is a fitted constant. The real lever is availability: which non-OUT
  rotation players actually play (Day-To-Day status, coach's decisions). That needs historical
  pregame injury data and is not modelled.
- Small deep-reserve prop sample (n = 4); use the secondary evaluation for reserves.
- Dates and players are dependent; retrospective results are exploratory, not confirmation.

## Commands
```bash
python minutes_structural_study.py --start 2026-10-27 --end 2026-12-07
python -m unittest discover -s tests -p test_minutes_structural_study.py
python research/minutes_budget_gap_check.py --start 2026-10-27 --end 2026-12-07
```
For prospective evidence, set start to 2026-12-10 (2026-12-11 to include M5b, 2026-12-12 for M5c)
and end to a completed slate date.
