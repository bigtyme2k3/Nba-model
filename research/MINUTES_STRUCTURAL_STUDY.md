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
  - **M5c — Damped Two-Sided Minutes Adjustment** (added Dec 9, 2026). It moves minutes
    toward a 240-minute team budget in both directions but does **not** enforce it. Rotation =
    the team's players with a baseline, not OUT, who played at least one of the team's last 10
    games (a team-game window, not 14 calendar days). Availability p is as in M5b.
    Gap = 240 − Σ p × baseline. Every change, up or down, is weighted by p × (40 − baseline), so
    low-minute players absorb most of it and starters little. A positive gap is handed out in
    full, capped at each player's headroom. For a negative gap only 30% of the excess is removed
    (`OVER_BUDGET_DAMPING`, the frozen damping hypothesis), capped so nobody goes below zero.
    Minutes held back by a cap are not passed on to other players. Minutes given to a partly
    available player count at only p in the team total. The run reports the budget gap that
    remains (see *M5c budget accounting*).
- **Discovery period (excluded from confirmation):** Oct 27–Dec 9, 2026. The designs were chosen
  after seeing the Oct 27–Dec 7 diagnostics.
- **Prospective start:** **Dec 10, 2026** for M3 and M5-lite; **Dec 11, 2026** for M5b, which
  was designed after M3/M5 were frozen and with hindsight diagnostics on the discovery dates;
  for M5c, **Dec 12, 2026 or the day after PR #40 is merged, whichever is later**. PR #40 was
  merged 2026-12-09T02:05:28Z (Dec 8 US Eastern), recorded in `M5C_MERGED_ON`, so **M5c's
  prospective evidence starts Dec 12, 2026**. With no merge date recorded, M5c would not be
  reported prospectively at all. Each model is reported
  prospectively only from its own start, and a range starting earlier leaves it out.
  M0–M5b formulas and evidence periods are unchanged by M5c; their retrospective output
  reproduces exactly. No tuning on prospective dates. M2's own Dec 9 protocol is unchanged.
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
  **M5c must also beat M5b and M2 directly.** These are paired date-block comparisons
  (`pairwise`: `M5c_vs_M5b`, `M5c_vs_M2`) on the same rows, over its own prospective dates.
  Beating M0 and M1 alone is not enough.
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

1. **As first specified:** a symmetric two-sided allocation. When the team was over budget,
   every rotation player was scaled by 240 / expected. **Failed:** prop MAE 4.510 (bias −1.57),
   +0.172 vs M0. Starters were worst at +0.51 [+0.29, +0.74].
2. **Diagnostic** (`research/minutes_budget_gap_check.py`, hindsight; it uses the day's latest
   snapshot). The baselines of the pool players who actually played sum to about 240 on
   average, so the baselines are well calibrated. But Σ p ≈ 12 while about 11 play, so expected
   team minutes average about 252, and about 71% of team-games look over budget. The slope of
   real slack on the predicted gap (through the origin) is:

   | Sample | Team-games | Gap > 0: slope (corr) | Gap < 0: slope (corr) |
   |---|---|---|---|
   | Alternate dates (`--step 2`), used to choose the constant | 290 | 0.88 (0.63) | **0.30** (0.30) |
   | Every date (`--step 1`), check | 576 | 0.92 (0.66) | 0.28 (0.29) |

   0.30 is the fitted value; 0.28 is the all-date check, not a different estimate. A shortfall
   is real room. Most of an excess is a rotation player who unexpectedly sits, not the others
   playing less. With 30% damping and the cut weighted by p × baseline, M5c was 4.196: still
   worse than M5b (+0.04). Against M5b it helped bench players by 0.05 and hurt starters by 0.09;
   both ranges excluded zero.
3. **Kept:** 30% damping, with cuts and adds using the same elasticity weight
   p × (40 − baseline).

The damping constant and the weighting were both chosen with this hindsight on the same rows.
The retrospective numbers below are therefore in-sample and optimistic.

Paired date-block differences in MAE (minutes; negative = M5c better), with 95% intervals:

| Kept M5c, Oct 27–Dec 7 | MAE (bias) | vs M0 | vs M1 | vs M5b | vs M2 |
|---|---|---|---|---|---|
| Prop rows, regulation (n = 568) | 4.149 (−0.45) | −0.189 [−0.36, −0.07] | −0.316 [−0.59, −0.10] | −0.006 [−0.03, +0.02] | −0.039 [−0.18, +0.07] |
| Every player who played (n = 927) | 4.460 (+0.12) | −0.193 [−0.34, −0.08] | −0.479 [−0.69, −0.27] | −0.030 [−0.06, −0.00] | −0.081 [−0.17, +0.00] |

Direct comparisons by group:

| Group (all players) | vs M5b | vs M2 |
|---|---|---|
| Starters (386) | +0.019 [−0.01, +0.05] | +0.030 [−0.08, +0.13] |
| Bench/mixed (541) | −0.064 [−0.11, −0.02] | −0.160 [−0.32, −0.03] |
| Deep reserves (222) | −0.048 [−0.12, +0.02] | −0.213 [−0.56, +0.07] |
| New-absence teams (335) | +0.003 [−0.01, +0.02] | −0.141 [−0.38, +0.07] |

On prop rows M5c is slightly worse than M5b for starters, +0.021 [−0.01, +0.05], and on
new-absence teams, +0.017 [+0.00, +0.04]. It is better for bench players, −0.055 [−0.10, −0.02].

Biases by role, all players: starters −0.34 vs M5b −0.16; bench/mixed +0.46 vs +0.78; deep
reserves +0.03 vs +0.37. Unlike M5b, M5c also changes teams with no listed absence.

Reading: M5c does not separate from M5b or M2 on prop rows. On all players it is marginally
ahead of M5b, with less bias. That is a small in-sample edge, not evidence; the prospective
test is the direct comparison with M5b and M2.

### M5c budget accounting

Each run reports `m5c_budget`: one entry per slate team and injury snapshot used, with
availability-weighted team minutes before (Σ p × baseline) and after (Σ p × (baseline + delta)),
the residual (after − 240), the minutes requested and applied, and the minutes left unallocated
by caps. Oct 27–Dec 7 (262 team-states):

| Before | After | Mean residual | Mean abs. residual | Over 240 after | Under 240 after | Unallocated |
|---|---|---|---|---|---|---|
| 246.8 | 249.2 | +9.2 | 10.5 | 69% | 29% | 0 (caps never bound) |

M5c is therefore an adjustment, not a budget. On average it moves teams further above 240. Full
shortfalls are handed out, but players with p < 1 count at p, and only 30% of an excess is
removed. The 30% is the hypothesis being tested: the diagnostic says most of an excess is
phantom, so closing it would be wrong.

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
For prospective evidence, set start to 2026-12-10 (2026-12-11 to include M5b, 2026-12-12 to
include M5c) and end to a completed slate date. `--step` must be at least 1.
