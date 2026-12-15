# Points and assists projection error audit (discovery only)

## Scope and relationship to prior work

PR #32 / `minutes_calibration.py` already computes actual-minutes-scaled stat MAE
on execution snapshots. PR #38 / [minutes and props diagnostics](MINUTES_PROPS_DIAGNOSTICS.md)
already finds injury redistribution over-projects. [M2](MINUTES_V2_STUDY.md) and
[M3/M5 challengers](MINUTES_STRUCTURAL_STUDY.md) have frozen prospective protocols;
this audit does not alter those rules, evidence windows or promotion gates.
The new question is how much error remains in points vs assists after a minutes
sensitivity, using the same first-observed, priced V1 cohort and line benchmark.

## Methods

- Discovery dates: Nov 16–Dec 14, 2026 inclusive, current V1 family and clean
  evidence epoch. Explicit CLI identifiers avoid mixing model generations; no tuning
  or promotional inference. Match one ledger record per Eastern slate date, matchup,
  player, and stat; reject duplicate semantic keys, invalid (including naive or
  post-tip) forecast timestamps, missing grade timestamps, non-binary outcomes,
  non-priced BET/PASS rows, ambiguous box matches, games without matching final scores,
  DNPs, invalid minutes and ledger/box or side-grade disagreements.
- Same-row comparison of V1 projection, recorded line, and the hindsight sensitivity
  of V1 at actual minutes. With forecast stat P, forecast minutes M, actual minutes m
  and observed stat Y, decompose P−Y exactly as
  (P−P×m/M) + (P×m/M−Y). The first term is the minutes component holding
  effective forecast rate fixed; the second is residual production at actual minutes.
  Neither is a causal decomposition, and the absolute errors do not add. The
  second includes usage, shooting/conversion, pace, opponent, chance and any
  misspecification. The tree model is nonlinear; scaling is not a model rerun.
- Same-row sensitivity to M2's frozen 25% minutes adjustment, holding effective
  rate fixed. This is not evidence for M2's separate prospective minutes study.
- MAE, RMSE, mean signed projection-minus-actual bias, date-block bootstrap paired
  MAE contrasts (2,000 draws, seed 20261215), recorded raw/market/published probability
  Brier and clipped log loss on the common subset. Sportsbook line is a threshold,
  not necessarily the market expectation.
- Descriptive groups: archived minutes adjustment, recorded vacancy metadata,
  projected role/risk, final box position and opponent, actual minutes shortfall
  of at least five, third-quarter/final margin of 20 or more. Postgame
  information is for explanation only; splits are not causal or multiple-testing-adjusted.
  Actual-minutes-at-least-10 sensitivity checks the role of short appearances.
  No inferred injuries or lineup states, usage inputs or opponent feature values
  are substituted for missing archival information.
- No paid calls, live artifacts, training, qualification, calibration, workflows,
  or publication. JSON to stdout; callers may save a private report.

## Discovery results

Base: `9b05ceb66547e0543b2a0e1daaf24bc352c555a3`, active epoch
`NBA_V1_CLEAN_2026-10-27`, family
`705947d1fed79a1a9f1ae95ec678d0e35882864f55a099b90638ecd0831542ff`.
4,041 matched forecasts, 27 dates. 171 additional candidate rows were not binary
graded (pending or void). No binary-graded candidates failed the join.

| Stat | n | Model MAE | Recorded line MAE | Actual-minutes-scaled MAE | M2-scaled MAE |
| --- | ---: | ---: | ---: | ---: | ---: |
| PTS | 2,282 | 5.183 | 4.938 | 4.376 | 5.102 |
| AST | 1,759 | 1.755 | 1.694 | 1.685 | 1.748 |

Paired model minus line MAE: PTS +0.245 [0.185, 0.309]; AST +0.061
[0.028, 0.087]. Hindsight minutes correction minus model: PTS −0.807
[−0.903, −0.718]; AST −0.069 [−0.097, −0.045]. M2 sensitivity minus model:
PTS −0.081 [−0.113, −0.053]; AST −0.007 [−0.018, +0.003]. Both M2-scaled
stat projections still trail the line.

PTS signed bias +0.575 = +0.505 minutes component +0.070 residual component;
AST −0.111 = +0.115 minutes component −0.226 residual. Among 937 PTS rows with
archived adjustment above +0.5 minutes, bias is +1.222, versus +0.125 on
1,345 unchanged rows. On 519 PTS rows with actual minutes at least five
below forecast, MAE is 6.210 and bias +5.149; the 1,763 other rows have
MAE 4.881 and bias −0.771. These are hindsight-conditioned groups.
On PTS rows in games separated by at least 20 points at the end of Q3
(280 rows), the minutes component bias is +1.692 vs +0.339 on the remaining
2,002; association, not evidence of pregame blowout predictability.
AST's residual bias is more negative in boosted rows (−0.430) than unchanged
rows (−0.084). Raw probability Brier scores still trail market (PTS 0.26779
vs 0.24969; AST 0.26754 vs 0.24459).

## Interpretation and review

Prioritize completing the frozen minutes-challenger prospective evaluation for
points; do not promote or retune it using these overlapping discovery dates.
For assists, prioritize prior-only production-rate and role/usage estimates; validate
any new challenger on fresh chronological holdout with a common market-line and
probability benchmark. Distinguishing passing opportunities, teammate conversions,
matchups and true blowout effects requires more timestamped feature evidence.
No claim of a betting edge; neither stat's active projection beats the line.
This diagnostic has no authority over live V1 or shadow promotion.

## Run

```bash
python research/prop_projection_error_audit.py --start 2026-11-16 --end 2026-12-14 \
  --epoch NBA_V1_CLEAN_2026-10-27 \
  --family 705947d1fed79a1a9f1ae95ec678d0e35882864f55a099b90638ecd0831542ff
python -m unittest discover -s tests -p test_prop_projection_error_audit.py
```
