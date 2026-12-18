# ESPN rebound opportunity proxy — independent shadow discovery

## Question and scope

Can a cheap, independent box-score model improve rebound projections by splitting
offensive and defensive rebounds and normalizing by expected team missed field
goals? V2 already reconstructs opportunity from ESPN play-by-play; this is an
isolated lower-data control, not a replacement for V2 and not a rebound-fade
strategy. No NBA.com tracking, new subscriptions, paid requests, live collectors,
workflow changes, training, qualification, or publication.

## Method (fixed before replay)

- Source snapshot `9b05ceb66547e0543b2a0e1daaf24bc352c555a3`; discovery Nov 16–Dec
  14, 2026, current V1 family and clean epoch. Dated scoreboard FINAL and complete
  ESPN player boxes only. Reject duplicate player IDs, inconsistent teams/dates,
  invalid or missing active shooting/rebound data, points totals not matching the
  final scoreboard, mismatched elapsed game duration, and incomplete minutes
  (within four rounded player-minutes of 240 + 25 per overtime). Overtime is
  normalized per elapsed team game minute, not per game.
- One first-observed priced BET/PASS REB ledger row per slate/matchup/player in
  the explicit epoch/family. Reject ambiguous keys, post-tip/naive timestamps,
  non-binary grades, invalid minutes/line/projection, and ambiguous final joins
  or ledger actual/grade mismatches. DNP and missing results are never zero.
- Resolve player identity/team from prior appearances only. Use dates at least
  two Eastern calendar days before the earlier of forecast generation and target
  slate. This reduces prior-night availability risk but cannot certify historical
  publication timestamps or revisions. Keep last ten same-team appearances,
  minimum five and 100 minutes, and ten completed games for each matchup team
  (minimum five). Prior-only inputs; no target-game values in projections.
- Simple rate = (sum OREB + DREB) / prior minutes. Compare rate times archived
  V1 minutes and frozen M2 minutes = base + 0.25 × (V1 adjusted − base).
  Also compare V1 projection scaled by M2/V1 minutes, not a model rerun.
- Miss proxy: estimate own team's missed FGs/minute using the equal-weight average
  of its prior own misses/min and the opponent's prior allowed misses/min;
  estimate opposing misses analogously. Historical own exposure = sum(player
  minutes × own full-game misses/min), opposing exposure analogously. Estimate
  offensive rebounds / own exposure × expected own miss rate, and defensive
  rebounds / opposing exposure × expected opposing miss rate; sum and multiply
  by M2 minutes. All parameters fixed; no search over weights.
- **This is not actual rebound-chance or conversion tracking.** Full-game misses
  are not on-court misses, exclude missed free throws, and cannot establish who
  was near a rebound or whether the ball was reboundable. No claim of causal usage
  redistribution. No probability model, ROI or betting recommendation.
- MAE, signed bias, RMSE vs same-row V1 and sportsbook line (threshold, not
  necessarily expected value); V2 common subset explicit. Paired date-block
  bootstrap (2,000 draws, seed 20261216), descriptive chronological early/later
  80/20 block (not independent holdout). Output JSON to stdout only.

## Discovery results

2,233 candidate forecasts; 2,012 included across 26 dates, all with V2.
323 of 329 final games met complete-box constraints (three additional box dates
had no score file). Exclusions: 90 non-binary grades; 66 missing/ambiguous final;
43 insufficient history, two identity/team failures, 20 recorded actuals differing
from matched final boxes. Coverage is conditional on complete boxes/quotes.

| Projection | Overall MAE | Later 6 dates MAE |
| --- | ---: | ---: |
| V1 | 2.1364 | 2.1395 |
| V1 scaled to M2 | 2.1330 | 2.1258 |
| V2 | 2.1120 | 2.0930 |
| Prior rate × V1 minutes | 2.1712 | 2.1226 |
| Prior rate × M2 minutes | 2.1128 | 2.0876 |
| Miss proxy × M2 minutes | 2.1123 | 2.0947 |
| Recorded line | 2.0567 | 2.0814 |

Later block Dec 7–14, 528 rows. Miss proxy minus simple rate-M2 MAE difference
−0.00046 overall [−0.00701, +0.00554] and +0.00716 later [−0.00151, +0.01232].
Miss proxy minus V1 −0.02401 [−0.05774, +0.00559]; vs V2 +0.00037
[−0.03028, +0.02861]; vs line **+0.05568** [+0.01764, +0.09234].
Negative delta is better. No demonstrated gain from this missed-shot proxy;
better minutes alone explain most of the small improvement over V1.

## Evidence quality finding — review separately

20 otherwise eligible REB actuals differ from the final box on the pinned
snapshot; 17 keep the recorded side grade and 3 would flip if the final box
were used. The three conflicting rows and dated final boxes were also checked
on current main at review time (Dec 16). No independent settlement verification
or source precedence decision is made. Do not silently rewrite results or call
these actual wagers.

| Date | Player | Recorded side/line | Ledger actual | ESPN final box |
| --- | --- | --- | ---: | ---: |
| Nov 21 | Saddiq Bey | OVER 4.5 | 5 | 4 |
| Nov 30 | Julius Randle | OVER 5.5 | 6 | 5 |
| Nov 30 | Tyler Herro | UNDER 3.5 | 3 | 4 |

Next: trace reconciliation and correction policy on these discrepancies before
using affected outcome evidence. Audit is exclusion-only; no changes to the
immutable ledger or settlement totals.

## Decision and review gate

Do not promote the missed-shot proxy. Keep the simple rate-M2 control available
for research only and wait for the frozen minutes studies; do not retune them.
Dates through Dec 16 are discovery; any future-date replay starts Dec 17 and
must be reported separately. A replay is not a timestamp-certified challenger
forecast. A future promotion proposal would require at least 14 populated
untouched dates and 500 observations, improvement vs V1, V2 and lines with
paired date-block uncertainty, nonregressing probability calibration, data
coverage, and independent explicit review. This experiment does not implement
probability scores or prospective collection, so it cannot satisfy that gate.

## Reproduce

```bash
python research/rebound_miss_proxy.py --start 2026-11-16 --end 2026-12-14 \
  --epoch NBA_V1_CLEAN_2026-10-27 \
  --family 705947d1fed79a1a9f1ae95ec678d0e35882864f55a099b90638ecd0831542ff
python -m unittest discover -s tests -p test_rebound_miss_proxy.py
```

Ten new focused tests and five existing minutes tests pass locally; pinned inputs
produce byte-identical JSON on repeated replay. The new code does not import
or depend on open research PR #53 or #54.
