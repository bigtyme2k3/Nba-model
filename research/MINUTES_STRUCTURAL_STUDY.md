# Experiment: structural minutes challengers M3 and M5-lite (research only)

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
- **Discovery period (excluded from confirmation):** Oct 27–Dec 9, 2026. The designs were chosen
  after seeing the Oct 27–Dec 7 diagnostics.
- **Prospective start:** **Dec 10, 2026.** No tuning on prospective dates. M2's own Dec 9 protocol
  is unchanged.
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

Secondary, every player who played (n = 927): M0 4.652 (−0.23), M1 4.938 (+1.87),
M2 4.540 (+0.29), M3 4.604 (+0.81), M5-lite 4.664 (+1.45). M5-lite over-projects bench players
(+2.13) and adds a little on teams with no listed absence.

Reading: all three challengers beat V1. Only M2 is separated from the baseline. M3 equals M0 when
every absence is prolonged, by construction. M5-lite's budget is accurate for teams with no
absence (expected 238.7 of 240), but the room it finds after a new absence is filled partly by
players outside its pool (call-ups, players returning after more than 14 days), so it over-projects.
That is a candidate revision for a separate, newly frozen version; it is not changed here.

## Known limitations
- Retrospective dates have one injury snapshot each, so most early-game rows are unusable. From the
  date the snapshot archive (PR #37) is live, each forecast can use the report published just before it.
- M3 and M5 deltas come from reconstructed profiles; M0, M1 and M2 are archived values.
- Small deep-reserve prop sample (n = 4); use the secondary evaluation for reserves.
- Dates and players are dependent; retrospective results are exploratory, not confirmation.

## Commands
```bash
python minutes_structural_study.py --start 2026-10-27 --end 2026-12-07
python -m unittest discover -s tests -p test_minutes_structural_study.py
```
For prospective evidence, set start to 2026-12-10 and end to a completed slate date.
