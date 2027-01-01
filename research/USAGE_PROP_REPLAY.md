# Usage redistribution: fixed-input ablation (research only)

**Discovery / freeze proposal:** January 1, 2027 ET. Follow-up to the exact
minutes replay in PR #78 and descriptive with/without profiles in PR #79.
No new predictive model, training, production forecast, collector, quota,
qualification, calibration, schedule or automatic promotion change.

## What we are testing

V1 replaces a player's projected minutes and usage with the opportunity
adjustment table, keeps historical rolling stats unchanged and computes
`usage_pace = usage * avg_pace / 99`. The previous M2 minutes-only trial
retained redistributed usage. To identify the incremental value of the existing
usage adjustment, evaluate a two-by-two paired ablation through the actual
archived estimator (not a linear stat multiplier):

| Arm | Minutes input | Usage input |
|---|---|---|
| M1 | Exact V1 model input | Exact V1 redistributed usage |
| U0 | Same M1 minutes | Original archived profile usage |
| M2 | Frozen 25% minutes redistribution | Exact V1 redistributed usage |
| M2U0 | Same M2 minutes | Original archived profile usage |

For U0 and M2U0, change only `usage` and its deterministic `usage_pace`
feature; all historical rolling rates, defense, pace, rest and other features
remain fixed. Reproduce the original V1 projection, original minutes, model
family and artifact, exact selected quote, probability and calibration before
admitting any forecast. No future stats enter any input. An unadjusted usage
input is the exact prior profile value from the original archive/runner,
not a current roster or assumed estimate. Check archived adjustment team and
base/adjusted usage against the reconstructed model inputs. The incremental
usage comparison requires unique archival ESPN player ID and normalized name,
consistent team and matching final played box ID/team. Exclude ambiguous
identity, missing input, date/usage/pace parity failures, missing outcomes and
DNPs, never label unknown as zero or available. No verified current roster
or injury source is introduced.

For unchanged usage inputs, counterfactual projections/probabilities are
identical to their controls. Report both all matched played stat forecasts
and the primary changed-usage cohort; otherwise unchanged rows dilute the
effect. Count unique player-games, not prop markets as independent players.
Use the fixed selected quote, sigma and original calibration for raw/calibrated
Brier/log loss (nonpush priced observations only), and paired MAE/bias for
stat accuracy. Whole-date bootstrap (2,000 draws, seed inherited from M2) is
exploratory for small date counts. Latest whole game per date, no selection
based on outcomes; failed newer known archive blocks an older fallback.

This tests the **existing V1 usage adjustment**, not the predictive value of
the with/without per-36 profiles or causal replacement effects. Those
descriptive rates cannot be injected into historical rolling features without
changing their meaning/double-counting minutes. A later explicitly frozen test
may use supported prior-only rate evidence in a separate intervention, with
adequate samples and no speculative adjustment for unsupported or prolonged
absences.

## Actual archival discovery, Dec 26–31

Final box/score files pinned to
`8bc4ec400de228232f1695a405b4173e9abb7635`. Ten immutable pre-tip input
commits were selected: the one available Dec 26 replay, the three previously
parity-certified Dec 28 archives, one Dec 29, one Dec 30, four Dec 31. Dec 27
not included in this selected archive set. Full input SHAs are below.
Exact model artifacts and pipeline calibration hashes checked, using Python
3.12, scikit-learn 1.3.2, numpy 1.26.4, pandas 2.1.4 and scipy 1.11.4 in an
isolated environment (the local default versions differ from the pinned
estimator). Final full rerun reproduced the independently reconciled aggregate
exactly. No historical forecast or evidence file changed.

Dec 26 archive rejected for calibration artifact hash mismatch (60 stat rows,
one game). No substitute calibration or fallback. In the nine remaining
archives, 1,310/1,310 stat projections passed original V1 parity; 40 lacked
a unique positive-minutes result box and were excluded. 1,270 played
stat forecasts passed usage and stable-ID/team safeguards: 254 unique
player-games across 19 games and four dates. 113 player-games had altered usage
(565 stat forecasts, 113 per target), with mean original usage increase
**2.665 percentage points**; 141 player-games had unchanged usage. No
usage-identity/parity exclusions among the 1,270 graded rows. Dates and
stat targets are dependent.

### Primary: changed-usage cohort (n=113 per stat)

Mean absolute error (lower is better). The M2 vs M2U0 comparison holds minutes
identical.

| Target | M1 | U0 | M2 | M2U0 | M2U0 − M2 |
|---|---:|---:|---:|---:|---:|
| PTS | 5.5530 | 5.2250 | 5.2666 | 5.0355 | -0.2312 |
| REB | 2.0081 | 1.9921 | 2.0178 | 2.0055 | -0.0123 |
| AST | 1.6696 | 1.6494 | 1.6686 | 1.6526 | -0.0160 |
| THREES | 1.0133 | 0.9756 | 0.9718 | 0.9491 | -0.0227 |
| PRA | 7.0437 | 6.7586 | 6.9083 | 6.6499 | -0.2584 |

At fixed original minutes, base usage also improves all five MAEs. At fixed
M2 minutes, exploratory paired date-block 95% intervals for M2U0 − M2:
PTS [-0.4068,-0.1222], REB [-0.0207,+0.0021],
AST [-0.0477,+0.0007], THREES [-0.0353,-0.0115],
PRA [-0.3381,-0.2040]. Four dates are too few for a promotion claim; these
are selected historical discovery slates, not prospective confirmation or
multiple-testing-adjusted intervals. Points bias moves from +0.8024 to
-0.2050, PRA +0.8857 to -0.1667. Consistent with V1's general usage load
overstating the extra opportunity in this sample; not proof of an injury
source error or causal mechanism.

Raw fixed-quote Brier improves on all five targets at M2 minutes; calibrated
Brier changes are small. This is not a betting/wager result. The all-matched
sample includes unchanged inputs (254 per stat): M2 → M2U0 MAE PTS
4.9107→4.8079, REB 1.8872→1.8817, AST 1.6170→1.6099,
THREES 0.9948→0.9848, PRA 6.2529→6.1380.

## Reproduce

Run only on trusted immutable repository model archives (existing pickle).
Use authorized local result and score files from the pinned result version
above. stdout only; no network collectors or paid API calls. The isolated
replay validates the same artifact/forecast/commit timing as PR #78.

```bash
python research/usage_prop_replay.py --commit 6cc47ba2bc8e807e10b8a0637942bb0c1ddc563e \
  --date 2026-12-28 --results-box data/raw/result_player_box_2026-12-28.csv > /tmp/usage-replay.json
python research/usage_prop_replay.py --aggregate /tmp/usage-replay*.json
python -m unittest discover -s tests -p 'test_usage_prop_replay.py' -v
```

| Eastern slate | Full immutable input commit |
|---|---|
| Dec 26 (rejected) | `f831d626fb4f9bbab7721884d5f39d2958a5ca15` |
| Dec 28 | `021c4038156c3d92fad01898328770006d58bab6` |
| Dec 28 | `6cc47ba2bc8e807e10b8a0637942bb0c1ddc563e` |
| Dec 28 | `f62c2471095e960521a2e4b3e63bca8419ae29d4` |
| Dec 29 | `1a70ad4806cd180877db3beacd51a2b34c90afd8` |
| Dec 30 | `48669534b1b3fe585b4cde145009bfaa34ec1f1b` |
| Dec 31 | `643cd5b0385aa4e2e38dae2d717104b29606f64c` |
| Dec 31 | `6a2fda04ef0de376a5e69e75f4649225c3caf60b` |
| Dec 31 | `4c5b65b81ba286c72fd385ef7ad2010d71e55da6` |
| Dec 31 | `de3c88be209498aa78421a2a5f643039f8c70296` |

## Review gate

64 focused tests pass (53 existing minutes, 7 new usage replay, 4 forecast
diagnostics). Default M2 replay and live runner behavior unchanged. Prior
PRs #78/79/82 passed architecture CI; new revision must run validation.
Continue the frozen ablation on at least the existing 14-populated-date /
500 unique played player-game downstream review gate, explicitly separate
changed usage samples, confirm stable results by stat and role and review
bias, probability and data coverage. Future historical-rate experiments use
the prior-only pair-profile methodology and separately frozen inputs.
No promotion, thresholds, new subscription or production changes.

January 1 follow-up: [historical first-absence usage residual (M2H)](HISTORY_USAGE_REPLAY.md)
evaluates a conservative prior-only player-specific usage adjustment using
the same archived estimator and M2 minutes. Retrospective discovery only;
unchanged baseline usage remains the comparison reference.
