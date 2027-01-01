# Teammate absences: production rate audit (read-only)

**Status:** exploratory as of December 24, 2026; insufficient confirmation. Frozen prospective dates begin December 25, 2026. Not a production adjustment, new fitted model, or wagering recommendation.

## Question and frozen protocol

Are a recipient's prior same-team production rates in the absence of their key statistical teammate more accurate than their pooled historical rates or existing V1 projections, at the **same archived V1 minutes**? This isolates the candidate rate adjustment from minutes redistribution; actual minutes are used only for descriptive rate measurements, never for target predictions.

- Regular season 2026–27, PTS, REB, AST, THREES, PRA. Deduplicate dated execution rows by normalized game/player/stat; latest timestamp strictly before recorded scheduled tip. Conflicting latest projections or minutes, invalid minutes, ambiguous identity, nonregular schedule, DNP, and missing actuals are excluded and counted. Only final dated ESPN box scores grade the recipient. This is a played, priced-archive sample, not the entire league.
- Select one donor for each recipient/stat from **earlier** completed same-team games only. Rank by total observed stat (not the target game or injury status) over the last 10 team games, min 5 played games and 100 minutes, exclude recipient, tie-break player ID. Donor's most recent prior played team must agree; recipient identity and team must agree with the final game for grading.
- Actual donor participation is positive played minutes (WITH), explicit DNP/zero minutes (WITHOUT_BOX), or, if the donor row is absent, a unique verified prior teammate with an explicit ESPN OUT report (WITHOUT_IMMUTABLE or WITHOUT_DATED). Unknown, ambiguous, conflicting, or missing evidence stays UNKNOWN. A positive played box overrides OUT for retrospective labels. These are game-level comparisons, not shared-floor on/off.
- Current predictive trigger: **only** immutable injury snapshots from the same slate, timestamped at or before the forecast. Use the latest eligible whole snapshot, never fall back to older OUT if the latest is missing/questionable/conflicting. Reject stale (>18h), duplicate timestamp batches, ineligible timestamps/dates, conflicting identities, non-ESPN or nonexplicit OUT. Filename precision is conservatively bounded by adding one second. When present, reported ID and team must agree. A donor name must be unique in prior played history.
- For descriptive target status and prior completed-game groups only, a dated injury CSV may be used if there was no eligible immutable snapshot, every row belongs to the slate and its latest scrape timestamp is at/before the verified forecast/tip and within 18h. These files are timestamped but **not immutable**; they do not trigger a current prediction. Prior game report cutoff uses earliest verified recorded scheduled tip from that game's pretip archive; without such a cutoff only box evidence classifies the game.
- Last 20 earlier played recipient games on that team; same-day and later games excluded, unknown status excluded. Both WITH and WITHOUT must have >=3 games and >=60 actual minutes each. Group rate = sum(stat)/sum(minutes). Pooled rate uses both known groups. The two fixed diagnostic projections are archived V1 projected minutes times pooled or WITHOUT rate. No fitted parameters. OUT-at-forecast cases remain in the comparison even if the donor unexpectedly played (intent-to-forecast).
- Report paired MAE and bias against V1 and pooled rate on identical rows, with 2,000 whole-date bootstrap replicates (fixed seed 20261224) for candidate-minus-baseline absolute error. Negative means improvement. Group descriptive differences are equal-weighted across qualifying team/recipient/donor pairs, without-minus-with per 36 minutes, not causal or predictive estimates.
- Review only after **per-stat** >=200 matched prospective observations across >=14 populated prospective dates and upper bounds of both paired 95% bootstrap intervals strictly below zero. Exploratory and prospective dates cannot be combined in one run. Passing this gate permits review only, never automated promotion. No workflow, training, minutes, odds, calibration, roster, dashboard, or production changes. No paid calls.

## Discovery results (Oct 27–Dec 23, 2026)

Source: `main` at `0a56fa193d2f7f3d8d126704565964fb36e1a123`. Snapshot directory `data/raw/injury_snapshots/<date>/` contained 70 immutable snapshots from Dec 8 onward. All 70, 65 dated injury CSVs, 42 dated box CSVs, four consolidated CSVs and both reused Python modules were hash-verified against pinned Git blobs. All 57 available execution-daily archives were read with their consumed fields retained for this local replay (not byte-identical copies). Nov 3 lacked an execution archive; earlier days also sometimes had no eligible rows. Prior history and dated box results are existing ESPN records, not a guarantee of historical revision-free availability. No new data purchase or network data ingestion.

14,777 selected-market archive rows, 276 invalid timestamp/identity rows, 14,501 selected player-stat rows, 14,270 graded (108 missing/ambiguous actuals; 123 DNP/invalid minutes). Seven graded rows excluded from donor comparison (two ambiguous/unresolved prior recipient; five identity mismatches). Among the 14,263 classified rows: 12,819 WITH; 314 WITHOUT_BOX; 438 WITHOUT_IMMUTABLE; 185 WITHOUT_DATED; 507 UNKNOWN. These counts are observations, not unique players, and can overlap across stats.

| Stat | With | Without box | Without immutable | Without dated | Unknown | Qualified pairs | Mean difference per 36 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PTS | 2930 | 76 | 101 | 30 | 125 | 14 | +2.33 |
| REB | 2782 | 56 | 77 | 37 | 122 | 4 | -0.04 |
| AST | 2304 | 63 | 81 | 46 | 61 | 12 | +0.70 |
| THREES | 2341 | 65 | 89 | 48 | 101 | 13 | -0.31 |
| PRA | 2462 | 54 | 90 | 24 | 98 | 11 | +5.05 |

Rebound absence coverage improves from 56 box-only observations to 170 with reports (77 immutable, 37 dated). But only four retrospective rebound pairs qualify. The user-facing with/without UI is not changed by this research.

492 preforecast immutable OUT observations, of which 456 already list the donor in the archived V1 vacancy-source field (36 not listed; this is not proof of the magnitude of adjustment). Of these 492, 436 lacked adequate prior splits. Only 56 qualified across stats, none for rebounds.

| Stat | Immutable OUT | Matched | Dates | V1 MAE | Pooled MAE | WITHOUT MAE | WITHOUT minus V1 (95% interval) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| PTS | 110 | 12 | 4 | 5.85 | 4.68 | 7.41 | +1.56 [1.08, 1.80] |
| REB | 78 | 0 | 0 | — | — | — | — |
| AST | 103 | 13 | 10 | 2.37 | 1.96 | 2.83 | +0.46 [-0.27, 1.40] |
| THREES | 103 | 18 | 3 | 1.20 | 1.07 | 1.16 | -0.04 [-0.16, 0.18] |
| PRA | 98 | 13 | 3 | 5.78 | 5.28 | 6.76 | +0.98 [0.46, 2.80] |

The conditional rate loses against the pooled comparator in every populated stat and does not show credible superiority to V1. Sparse, selected samples, shared dates/games, teammate/role changes, and mutable historical results limit inference. Do not use these exploratory results to tune thresholds or claim causal effects. Preserve unknowns, accumulate clean point-in-time observations, and prioritize existing minutes accuracy research rather than adding a production rate adjustment.

## Reproduce from repository root

```sh
python research/teammate_absence_study.py --start 2026-10-27 --end 2026-12-23
python -m unittest discover -s tests -p test_teammate_absence_study.py -v
```

The script emits a JSON report to stdout and does not write data or invoke networks. For later reviews use a separate date range beginning no earlier than December 25. The input archive must include earlier completed games and injury evidence. The 120-day cap is explicit. Missing execution and unresolved identities are reported, not imputed.

