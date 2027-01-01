# Stat-specific opportunity residual (M2O)

## Frozen discovery design (January 1)

Purpose: test whether prior-only player-specific opportunity improves the
existing M2 minutes / unchanged baseline usage predictions, independently
of the historical usage residual M2H. No live authority or retraining.
The archived V1 prop estimator has no independent forward FGA, 3PA, assist
rate or rebound rate features. Do not replace rolling historical inputs
with hypothetical forward rates. This is an additive post-estimator shadow
challenger, **not** a trained attempts model.

Reuse the trusted PR #79 pair producer and same-commit input hashes, prior
team/ID, first observed nonappearance, new OUT only, recipient report-status,
5-with/3-without and unsupported-donor denominator gates in
[historical usage replay](HISTORY_USAGE_REPLAY.md). Each stat independently
needs coherent finite, nonnegative, exposure-weighted per-36 contrasts. For
PTS additionally require FGA/36 change of the same nonzero sign as PTS/36;
for THREES require the same for 3PA/36. These are attempt-direction gates,
not a forecast of attempts or evidence of conversion efficiency. REB and AST
use their own count rates; PRA uses its own observed combined-count rate
because the archived PRA estimator is independent. PRA is correlated with
the separate counts, not a fifth independent result.

At fixed M2 minutes M and unrounded M2U0 prediction P, define B=36P/M.
For historical with/without per-36 rates W/N, only when (N-W)(N-B)>0
use signed min(abs(N-W),abs(N-B)) times s/(s+5), s=min(n_with,n_without), including both target and attempt support when gated.
Otherwise zero (avoid double counting the role already reflected in P).
Weight across all eligible new donors by archived donor baseline minutes
(including unsupported donors as zero); convert to game units by M/36.
Cap absolute adjustment to 10% of P, a deliberately conservative unfitted
output bound; negative/zero/nonfinite bases and bad evidence fall back
exactly to M2U0. Do not change minutes, usage, usage_pace, rolling rates,
trained artifact, quote, sigma, calibration or decision thresholds.
Require exact M2U0 reconstruction (rounded prediction and fixed-quote
probabilities) before applying a nonzero adjustment. Do not reinterpret
unlisted players as confirmed available.

Use the 10 fixed archived forecasts and pinned result data from
[usage ablation](USAGE_PROP_REPLAY.md); latest eligible game snapshot only,
including rejection of invalid latest archives. Report separately the
whole, supported and affected stat-specific cohorts, paired date-block
intervals, changed forecasts, fixed-quote probability and bias. These
retrospective discovery dates were used for prior experiments; no prospective
claim. Do not tune after reviewing results. Minimum prospective review
gate remains 14 populated dates / 500 unique played player-game observations,
with explicit affected-support coverage by stat.

## Results — Jan 1 discovery replay (Dec 28–31)

All 10 reports had same-commit pair evidence; Dec 26 still rejected on the
original calibration hash gate. Exact prior archive usage comparison, row
metadata, M1/U0/M2/M2U0 rounded predictions and fixed-quote probabilities
reproduced for every row in all 10 reports. 1,310/1,310 original V1 parity,
1,270 graded stat rows / 254 unique played player-games across 19 games.
105 stat rows had first-absence support (24 player-games); 83 nonzero
adjustments (24 player-games, 3 dates), 82 rounded forecasts changed.
No failed counterfactuals in the graded sample. In each stat, 180 player-games
had no newly OUT proxy and 3 were excluded on recipient report uncertainty.
Of 35 initially supported scoring pairs, 10 PTS pairs disagreed in FGA
direction and 12 THREES pairs disagreed in 3PA direction. These repeated
donor/recipient observations are not independent. Missing/unsupported pair
evidence produces unchanged output.

| Stat | Supported | Affected | M2U0 MAE affected | M2O MAE affected | Difference |
|---|---:|---:|---:|---:|---:|
| PTS | 17 | 15 | 3.2140 | 3.3147 | +0.1007 |
| REB | 24 | 18 | 1.9183 | 1.9689 | +0.0506 |
| AST | 24 | 16 | 2.0056 | 1.9950 | -0.0106 |
| THREES | 16 | 14 | 1.1600 | 1.2071 | +0.0471 |
| PRA | 24 | 20 | 5.9885 | 6.0785 | +0.0900 |

Whole matched sample, 254 per stat, M2U0 → M2O: PTS 4.8079→4.8138,
REB 1.8817→1.8853, AST 1.6099→1.6093, THREES 0.9848→0.9874,
PRA 6.1380→6.1450. Raw/calibrated fixed-quote Brier both worsened for four
stats and improved slightly for assists; only 8–17 priced rows per affected
target. Paired date-block 95% intervals of affected MAE differences:
PTS [-0.4750,+0.5000], REB [-0.0633,+0.2267],
AST [-0.0300,+0.0200], THREES [+0.0033,+0.0740],
PRA [-0.5033,+0.5800]. Only 3 dates and correlated stats, no independent
prospective confirmation or multiple-testing adjustment. PTS and THREES
bias improved but accuracy worsened; REB and PRA bias also worsened.
Historical output residual did not beat the baseline on 4/5 stats. Do not
choose the marginal assist improvement from this same discovery sample.
Neither M2H nor M2O justifies changing predictions in production.

## Validation and reproduction

Run trusted archived model pickle and checked-out trusted PR #79 producer
(commit `5c6580f4b95ae30cb776dbf9f62c504f22e0ccbe`) only. Same 10 archives
and pinned results as the usage ablation, no network collector or API calls.

```bash
python research/stat_opportunity_replay.py \
  --commit 6cc47ba2bc8e807e10b8a0637942bb0c1ddc563e --date 2026-12-28 \
  --results-box /local/result_player_box_2026-12-28.csv \
  --pair-producer /trusted/pr79/rotation_pair_profiles.py > /tmp/opportunity-report.json
python research/stat_opportunity_replay.py --aggregate /tmp/opportunity-report-*.json
python -m unittest tests.test_stat_opportunity_replay tests.test_history_usage_replay tests.test_usage_prop_replay
```

89 focused tests (53 minutes, 7 usage, 12 historical usage, 13 stat
opportunity, 4 diagnostics) pass. Continue frozen comparison and inspect
supported samples and rate precision with prospective dates; no new paid
source, production feature, schedule, training, promotion or threshold
change. Next research: separately measure whether predicted attempt,
assist and rebound rates themselves match actual prior-only outcomes
at observed minutes, before adding an independent forward-rate feature.

Follow-up: [elementary opportunity rate validation](OPPORTUNITY_RATE_VALIDATION.md)
measures prior per-36 attempts, assists and rebounds directly, at both fixed
predicted and observed playing time, before further output adjustments.
