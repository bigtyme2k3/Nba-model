# Rebound opportunity diagnostic — fixed prior-only protocol

**Frozen December 24, 2026. First prospective slate December 25, 2026.**
Read-only research comparisons using the existing advanced box-score warehouse.
No new fitted model, probability distribution, production feature list, betting
qualification, odds requests, training, scheduling, or dashboard publication.
All results through December 24 are exploratory, including the previously
observed rebound production diagnostics (draft PR #73). No promotion is implied.

## Hypothesis and fixed comparisons

Rebound opportunities could explain residual player rebound production at the
same projected minutes. Hold the original V1 projected minutes fixed in every
comparison. Use the latest valid pre-tip archived REB forecast per slate,
normalized game and player; select solely by timestamp, never outcome. Compare:

1. **V1:** unchanged archived projection.
2. **Prior-rate control:** pooled player rebounds / player minutes × V1 minutes.
3. **Absolute opportunity diagnostic:** predicted minutes × (prior offensive
   rebound fraction × expected offensive opportunities/minute + prior defensive
   rebound fraction × expected defensive opportunities/minute).
4. **Context-only V1 diagnostic:** V1 projection × (absolute opportunity / prior-rate
   control); when the control is zero, this variant is missing, not zero.
   This is a deterministic research perturbation of an archived forecast,
   not a fitted or deployed model. The context-only comparator was added after
   the first exploratory absolute comparison on December 24, before prospective
   dates. Both comparisons are fixed for future evidence; no retrospective
   subgroup selection is represented as confirmation.

Use [warehouse definitions](ADVANCED_METRICS_WAREHOUSE.md) for team offensive
opportunities = team OREB + opponent DREB, defensive opportunities = team DREB +
opponent OREB, and player estimated opportunity exposure = team opportunity
counts × player minutes / actual game duration (subject to warehouse reconciliation
and feasibility). These are counts of rebound events, not true tracking chances.

- Prior player window: the last 10 same-team regular-season played observations
  strictly before target Eastern slate date; require at least five valid
  observations and 100 observed minutes jointly for the player-rate and opportunity
  control; pool counts/denominator exposure rather than averaging per-game ratios.
  Invalid estimated opportunity values are omitted within this fixed window
  (never reach further back to replace them). Require positive overall offensive
  and defensive denominators and OREB + DREB = total player rebounds.
- Prior team windows: last five regular-season accepted games per team strictly
  before the target date, all with known reconciled player context, game duration,
  and valid offensive/defensive opportunity totals. Fail closed when any is
  unavailable. Expected own offensive opportunities/minute is the equal mean of
  own pooled offensive opportunities/minute and opponent pooled defensive
  opportunities/minute; take the symmetric mean for expected defensive opportunities.
- Use unique **prior** player ID and latest prior team's membership in the
  archived game matchup; do not find the target-game player's team from target
  actuals, future appearances, or reconstructed injury absences. Unknown identity,
  ambiguous dates/teams, missing data and trades that cannot be resolved using
  earlier appearances are excluded. Target-game position is not a feature;
  position subgroups use the latest prior position. Actual identity is checked
  only after features are fixed.
- Grade from dated raw player boxes (exact normalized game/player and matching
  player ID/team for paired candidates), with explicit regular-season schedule
  type, positive actual minutes, and nonmissing integer rebound count.
  Do not assume missing records are zero or infer injury status.

## Uncertainty and review gate

Report all graded V1 coverage and same-row MAE, RMSE, bias, coverage exclusions,
position groups, and paired date-block bootstrap differences (candidate-control;
2,000 whole-slate resamples, deterministic seed 20261224; negative favors
candidate). The context-only paired denominator may differ if the prior control
is zero. Report both predeclared comparisons; no choosing the winner after
looking at future results. A review-only gate for the absolute comparison is
at least 14 populated prospective dates, 500 eligible player-games and upper
95% paired MAE interval below zero against *both* controls. Context-only
comparison uses the same sample gate against V1. These gates are necessary
but not sufficient, and are not multiplicity-adjusted or activation permissions.
Inspect effect size, position, coverage, downstream probability calibration,
and forward provenance before any separately authorized promotion.

## Exploratory replay at main 0a56fa193d2f7f3d8d126704565964fb36e1a123

Archive date range October 27–December 23, 2026 (38 populated graded slates).
Warehouse built from pinned current-season four CSV files through Dec 22,
exclusive cutoff Dec 24; actual targets use dated box CSVs, including Dec 23.
The local validation copy retained every archived REB PROP row and all fields
consumed by the study (other markets and unused row fields stripped for transfer).
Dated box files and warehouse input CSVs were unchanged; original execution file
hashes will differ from the reduced local copy. No rows selected by outcomes.

- 3,188 retained archived REB rows; 62 invalid timestamps/identities;
  3,126 selected; 27 DNP or zero-minute and 23 unresolved/ambiguous actuals;
  3,076 graded V1. One missing execution file (Nov 3), not assumed zero.
- 2,782 paired opportunity comparisons (90.4% of graded V1): 238 missing team
  opportunity context, 54 missing player opportunity context, one unknown or
  ambiguous prior player, one actual identity mismatch. No zero-control rows
  omitted from the context-only comparison in this sample.

| Same-row diagnostic | n | MAE | Signed bias | RMSE |
|---|---:|---:|---:|---:|
| Archived V1 | 2782 | 2.1325 | -0.0071 | 2.7551 |
| Prior rebounds/minute | 2782 | 2.1860 | +0.3957 | 2.8021 |
| Absolute opportunity | 2782 | 2.1775 | +0.3687 | 2.7973 |
| V1 × opportunity/prior-rate | 2782 | 2.1373 | -0.0260 | 2.7699 |

Absolute opportunity minus V1 MAE +0.0450 (95% paired date-block interval
[+0.0122,+0.0757]); versus prior-rate -0.0085 [-0.0193,+0.0013].
Context-only minus V1 +0.0047 [-0.0042,+0.0135].
**No overall improvement over V1.** No position shows a convincingly improved
context-only result, and no new live feature is justified. Center-only absolute
opportunity beats the pooled-rate control (difference -0.0439
[-0.0702,-0.0155]) but not convincingly against V1, so this is not a separate
center rule. No probability forecasts were generated and no gambling outcomes
are inferred. The source warehouse is retrospectively date filtered; historical
stat corrections may differ from strictly point-in-time snapshots.

## Reproduce

From repository root, use existing data only, a fresh isolated DB path, and
read-only CLI output. This example uses the current season only (no injury
reconstruction because the study does not use absence status):

```sh
python research/advanced_metrics_warehouse.py --raw data/raw \
  --db /tmp/nba-rebound-opportunity-dec24.sqlite --as-of 2026-12-24 \
  --source-commit 0a56fa193d2f7f3d8d126704565964fb36e1a123 --hoopr-years --no-injuries
python research/rebound_opportunity_study.py --db /tmp/nba-rebound-opportunity-dec24.sqlite \
  --start 2026-10-27 --end 2026-12-23
python -m unittest discover -s tests -p test_rebound_opportunity_study.py -v
python -m unittest discover -s tests -p test_advanced_metrics_warehouse.py -v
```

Future prospective evaluations need a freshly built warehouse at or after
the evaluation end date, with completed archived games covering the preceding
windows; use `--start 2026-12-25` and a completed-slate end. Keep prospective
ranges separate from exploratory ranges; no workflow is enabled. The test
suite includes prior-day filtering, identity ambiguity, missing context,
regular-season eligibility, pre-tip dedup/conflicts, exact formula arithmetic,
zero-denominator sensitivity, date-block resampling and read-only input hashes.
Local validation: 11 new tests and 10 existing warehouse tests passed. Full
repository CI not yet verified.
