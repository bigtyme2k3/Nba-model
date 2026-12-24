# Primary assist-leader absence proxy — Dec 16, 2026

**Status: negative discovery result; not qualified, not promoted.** No true tracking, NBA.com input, new subscriptions, network collection, odds requests, training, prediction, or production mutations. This experiment is distinct from the paused passing-tracking study.

## Policy frozen before replay
- Hypothesis: when the team's leading recent assist creator is reported OUT, a recipient may have greater per-minute creation. Historical actual assists are a proxy, not ball-handler time, potential assists, or assist conversion.
- Discovery dates Nov 16–Dec 14, 2026, active family `705947d1fed79a1a9f1ae95ec678d0e35882864f55a099b90638ecd0831542ff`, epoch `NBA_V1_CLEAN_2026-10-27`. Use one unique exact-priced, binary-graded immutable pretip AST forecast per player/game; original forecasts and actual outcome reconciliation are unchanged.
- History: use final ESPN result boxes and matching final scoreboard identity from Oct 27 forward, ending two Eastern calendar days before each target slate. The last ten available completed team games define the window. A player qualifies for leader ranking with >=5 played games, >=100 minutes, then rank assists per game. Highest must have >=4 AST/game and lead the second by >=0.5. This is a deliberately conservative assist-leader proxy, not proof of primary possession responsibility.
- Activation: the frozen recipient-specific `vacancy_sources` field must explicitly list this leader; the existing redistribution code populates it for recent-rotation OUT donors that gave the recipient minutes. Blank/other donor is not evidence that the leader played. Actual target absence/played status is never a predictor or selection criterion; report it descriptively after grading.
- Recipient history: >=5 played games and >=100 minutes. Split only on the same leader's explicit played and DNP box rows, at least two games and 60 min each. Missing rows are unknown. Use the full lagged rate as control; shrink the historical DNP-only assist rate toward this control using 180 pseudo-minutes. Both arms use the exact same frozen projected minutes to avoid adding another minute redistribution. No change to V1 or V2.
- Compare raw prior rate, V1, V2 and archived line on matched observations. Report MAE, bias and slate-clustered paired bootstrap (descriptive; tiny number of clusters). The fixed thresholds and shrinkage are research assumptions, not optimized. No ROI inference because this is a projection test. Current historical box corrections/availability at forecast time cannot be independently established; two-day lag is necessary but not proof. No retrospective result counts toward prospective confirmation.

## Actual replay
Used checked-out data and ledger commit `9b05ceb66547e0543b2a0e1daaf24bc352c555a3`, with existing final box artifacts only. All 329 scoreboard final game IDs across the observed history join to accepted boxes; three empty box dates (Nov 3, Nov 26 and Dec 9) had no separate score artifact, so no game was inferred for them.

| Filter | Count |
|---|---:|
| Active-family AST forecasts, 27 distinct slates | 1,839 |
| Matched primary-assist-leader vacancy, 12 slates | 62 |
| Matched split-supported observations, 4 slates | 10 |
| Distinct leaders among supported split observations | 1 |

All ten split-supported forecasts concerned the same Detroit leader, Cade Cunningham. The primary flag was recorded pre-tip, not verified postgame absence: out of all 62 forecasts, the leader had an explicit played target-box record in two and was absent from the target-box roster / unresolved in 60. Neither missing row nor lack of a flag is a verified DNP. Therefore this is not a causal estimate of an injury's impact.

| Arm | MAE, all 62 primary-vacancy forecasts | MAE, 10 split-supported forecasts | Bias, 10 |
|---|---:|---:|---:|
| V1 | 1.792 | 1.606 | +0.272 |
| V2 | 1.721 | 1.449 | +0.623 |
| Archived market line | 1.613 | 1.700 | +0.900 |
| Raw prior AST/min x archived projected minutes | 1.684 | 1.475 | +1.223 |
| Shrunk DNP assist-rate arm | — | 2.019 | +1.887 |

The adjustment worsened matched MAE vs the raw prior rate by 0.544 assists and vs V2 by 0.570 assists. Four-slate resampling provides only fragile descriptive intervals; all supported rows share one leader, so they cannot independently establish general performance. The correct decision is to keep both models unchanged.

## Next evidence gate, existing sources only
The existing immutable injury-snapshot archive begins in the repository on Dec 8. Preserve future dated pretip snapshots and complete game identities; compare archived OUT flags to observed played/DNP or explicit unknown rather than retroactively relying on the mutable injury file or target outcomes. A new prospective study can use the same predeclared leader and split rule plus separately registered timestamped absence evidence, only if adequate historical examples accumulate. Require >=100 eligible split-supported props, >=20 slates and >=10 distinct leaders before even considering a paired improvement over V2; independent forward holdout and owner review are mandatory. No new subscriptions or paid requests and no automated deployment.

## Run
```sh
python -m research.primary_handler_absence_shadow --root .
```
Outputs JSON to stdout; no published reports or ledger mutations. Synthetic tests exercise lag, exact donor activation, no inference from absent roster rows, ambiguous leader, split shrinkage, target grade separation and clustered uncertainty.
