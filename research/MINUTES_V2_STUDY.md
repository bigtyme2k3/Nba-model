# Minutes V2: fixed-weight redistribution challenger (research only)

Frozen December 8, 2026. Candidate = baseline + 0.25 * (V1 adjusted - baseline).
Compare against baseline (0) and current V1 (1) on identical matched player-games.
No production forecast, injury decision, usage adjustment, odds, calibration, ledger,
schedule, or bankroll changes. This study compares conditional minutes for players who played;
it is not an availability model. Never use its predictions to clear OUT or uncertain players.

## Retrospective evidence (exploratory)
- Nov 24–27: 295 matched observations, three populated dates. MAE for weights
  0, .25, .5, .75, 1: 3.9115, 3.8225, 3.8441, 3.9676, 4.1671.
- Dec 4–7: 195 matched observations across four dates. Fixed .25 MAE 4.2001;
  baseline 4.2087; V1 4.4462. Candidate beat V1 on four dates but was
  essentially tied with baseline overall. Both samples are retrospective and
  were selected after observing the existing aggregate minutes audit.
- Dec 4–7 increased-opportunity subset: n=77, MAE 4.4951 vs V1 5.1182;
  baseline 4.5169. No proof of a betting edge.

## Prospective protocol
Start Dec 9, 2026. No tuning on this period. Use the existing dated execution
snapshots and final player-box files, exactly one valid pre-tip observation per
player/game with baseline, adjusted and actual minutes. Missing inputs, DNPs,
ambiguous matches and invalid projections are excluded and counted. Compare
same-row MAE, RMSE, signed bias and within-five-minute accuracy. Inspect
projected role and opportunity-up subsets. No historical confirmed-lineup
assumptions. This is a replay of a frozen deterministic transformation, not a
claim that separate V2 live forecasts were actually recorded.

Uncertainty (frozen before Dec 9): paired date-block bootstrap of the MAE
difference, candidate .25 minus each control (0 and 1), resampling whole slate
dates with replacement (2,000 draws, seed 20261209), reported overall and per
subset under `date_bootstrap`. Negative favours the candidate. Report the
observed difference, the 2.5–97.5 percentile interval and the share of draws
favouring the candidate. With fewer than about ten dates the interval is coarse
and only descriptive. Retrospective check, Dec 4–7 (4 dates): vs baseline
-0.009 [-0.171, 0.062]; vs V1 -0.246 [-0.338, -0.187].

Proposed review gate (not an automatic promotion): at least 14 populated
prospective dates and 500 eligible player-games; compare both controls,
require meaningful improvement against both with date-block uncertainty,
inspect bench and starter error, and validate downstream prop projections
separately before proposing any live change. Extend the study if results are
inconclusive. No workflow is enabled by this branch.

## Commands
Run from repository root, using existing archived inputs only:

```bash
python minutes_v2_study.py --start 2026-11-24 --end 2026-11-27
python minutes_v2_study.py --start 2026-12-04 --end 2026-12-07
python -m unittest discover -s tests -p test_minutes_v2_study.py
```

For future dates, set start to 2026-12-09 and end to a completed slate date.
The script prints JSON only and has no collectors or publication.
