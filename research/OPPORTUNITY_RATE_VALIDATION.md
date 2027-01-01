# Opportunity rate validation (R5/R10/R20/R10H)

## Frozen retrospective discovery protocol — January 1

Measure the elementary count forecast before proposing another downstream
prop adjustment. The same 10 archived forecasts and authorized final box
and score files from [usage replay](USAGE_PROP_REPLAY.md) are the initial
discovery cohort; prior V1 parity, final score and stable ID/team match
remain mandatory. Reuse PR #79's trusted optional prior-rate profile
producer with same-commit logs, injury snapshot, forecast and input hashes.

For each player, strictly prior same-team current-stint valid positive-minute
box observations in the last 120 days, including valid overtime exposure.
R5/R10/R20 are exposure-weighted per-36 rates (36 times sum(count) divided
by sum(minutes)) over the last 5/10/20 such appearances. Require the full
window and all stat observations in it; never treat missing as zero, skip
missing stat rows or transfer former-team history. No use of the target game's
box score in the rate. FGA, 3PA, FTA, AST, REB evaluated independently.
R10 is the frozen reference; compare R5 vs R10 and R20 vs R10 only on
the common covered rows. Report all individual coverage separately.

R10H is the first-observed new-OUT donor residual rate challenger, at the
same R10 rate baseline. Use existing 5-with/3-without, stable ID/team,
new-OUT prior history and recipient status gates. Apply only coherent
nonnegative per-36 contrasts; same-direction residual capped at remaining
difference from R10, shrink s/(s+5), weight by prior donor projected minutes
including unsupported donors as zero, limit delta to 10% of R10. Zero base,
missing/ambiguous evidence or unsupported cases keep R10. No fit, no
tuning, no downstream model override. Record supported and active rows
separately.

Estimate game count as prior rate times exposure /36. Grade against final
actual count using M0/M1/M2 projected minutes and a diagnostic actual-minutes
oracle; actual minutes are **not** available pre-tip. At the same R10 rate,
predicted-minute count error = minute error component (rate times projected
minus actual minutes /36) + rate error component (oracle minus actual count).
Report mean absolute components separately, not additive MAE contributions
because they can cancel. Exposure-weighted rate MAE = 36 times sum of
absolute oracle count errors divided by total actual minutes, avoids
overweighting short stints. Report count MAE/bias and paired date-block
intervals on common comparison rows; separate support and coverage.
No new projected efficiency model (offensive conversion is a later task).
Do not choose a lookback window based on these same discovery dates.
At least 14 populated prospective dates/500 unique played player-games
and explicit supported coverage per stat before review. No V1 authority,
model training, live publication, threshold or API changes.

## Results — December 28–31

All 10 archives had valid same-commit evidence; Dec 26 still rejected
on calibration hash. Reproduced the original usage ablation summary
exactly on every archive; original V1 parity 1,310/1,310, 1,270 graded
stat forecasts. Latest game snapshots give 254 played player-games, 19
games, 4 dates, and 1,270 elementary count outcomes (no missing final
counts). For each field, 250/254 have R5 (98.4%), 242/254 R10 (95.3%),
223/254 R20 (87.8%), 242 R10H. All R20 rows also have R5 and R10.
No observed three-point rate exceeding FGA in any of the four arms;
these experiments are independently estimated, not constrained team
possession allocation models.

**Same 223 player-games for every window; game-count MAE**, even with
actual minutes supplied (diagnostic, not pre-tip).

| Target | R5 | R10 | R20 |
|---|---:|---:|---:|
| FGA | 2.3461 | 2.2151 | 2.2214 |
| 3PA | 1.4386 | 1.2897 | 1.2762 |
| FTA | 1.8592 | 1.8331 | 1.7932 |
| AST | 1.5202 | 1.4541 | 1.4324 |
| REB | 1.7227 | 1.6292 | 1.6723 |

Same 223, using M2 projected minutes instead:

| Target | R5 | R10 | R20 |
|---|---:|---:|---:|
| FGA | 2.6463 | 2.5571 | 2.5958 |
| 3PA | 1.4715 | 1.3543 | 1.3613 |
| FTA | 1.8935 | 1.8621 | 1.8258 |
| AST | 1.6225 | 1.5506 | 1.5216 |
| REB | 1.9620 | 1.9009 | 1.9444 |

R10 outperforms R5 on all five targets in both exposure comparisons.
R20 is competitive; retain R10 as frozen comparison reference, not an
approved choice of optimal horizon. R5 vs R10 on 242 matched rows at
actual minutes: MAE increases +0.1243 FGA, +0.1442 3PA, +0.0040 FTA,
+0.0524 AST, +0.0913 REB. R20 vs R10 actual-minutes differences on
223 rows: +0.0063, -0.0135, -0.0399, -0.0217, +0.0431 respectively.
Four dates only; do not optimize by stat on this discovery cohort.

**R10 on 242 matched player-games** (mean absolute game-count error):

| Target | M0 projected minutes | M1 projected minutes | M2 projected minutes | Actual minutes oracle | Absolute minutes component |
|---|---:|---:|---:|---:|---:|
| FGA | 2.5922 | 2.7018 | 2.5815 | 2.2549 | 1.3390 |
| 3PA | 1.3485 | 1.4308 | 1.3557 | 1.2956 | 0.5413 |
| FTA | 1.8389 | 1.8352 | 1.8332 | 1.7921 | 0.3584 |
| AST | 1.5750 | 1.6316 | 1.5842 | 1.4836 | 0.3979 |
| REB | 1.8134 | 1.9058 | 1.8308 | 1.5961 | 0.7362 |

M2 improves over M1 for all five, though M0 is slightly better than M2 for
3PA, AST and REB. Significant opportunity variability remains even with
perfect playing-time knowledge. That residual is not a causal breakdown
and absolute components do not add to MAE. Exposure-weighted actual-minute
rate MAE per 36: 2.9865 FGA, 1.7159 3PA, 2.3735 FTA, 1.9649 AST, 2.1138 REB.

**R10H first-absence adjustment**, 99 active stat rows across 24
player-games, 3 dates. In all five fields each R10H has 24 supported
player-games; nonzero changes vary by stat.

| Target | Active n | R10 oracle | R10H oracle | R10 M2 minutes | R10H M2 minutes |
|---|---:|---:|---:|---:|---:|
| FGA | 18 | 2.0076 | 2.0416 | 2.5699 | 2.6044 |
| 3PA | 18 | 1.1566 | 1.2600 | 1.2551 | 1.3251 |
| FTA | 22 | 2.3750 | 2.3534 | 2.3925 | 2.3682 |
| AST | 20 | 1.6557 | 1.6466 | 1.7743 | 1.7361 |
| REB | 21 | 1.5868 | 1.5433 | 2.0447 | 2.0613 |

Paired date-block exploratory actual-minute MAE difference intervals:
FGA [-0.0696,+0.1556], 3PA [+0.0270,+0.1579],
FTA [-0.0794,+0.0233], AST [-0.0202,+0.0162],
REB [-0.1428,+0.0437]. No prospective or multiplicity-adjusted evidence.
With projected minutes, FGA/3PA/REB worsen and FTA/AST marginally improve.
Do not promote any of these modifications or select a favorable stat on
this discovery sample.

## Reproduce and next work

Trusted PR #79 producer commit `37c70243d91ca377a6f33900d2f0e04c79a7d22e`
and the same immutable archives and pinned result sources as prior replays.
No new paid API use. Only run trusted local code and model archives.

```bash
python research/opportunity_rate_validation.py \
  --commit 6cc47ba2bc8e807e10b8a0637942bb0c1ddc563e --date 2026-12-28 \
  --results-box /local/result_player_box_2026-12-28.csv \
  --pair-producer /trusted/pr79/rotation_pair_profiles.py > /tmp/rate-report.json
python research/opportunity_rate_validation.py --aggregate /tmp/rate-report-*.json
python -m unittest tests.test_opportunity_rate_validation
```

96 focused tests pass (89 previous plus 7 new); PR #79 29 rotation tests.
Raw reports remain local; no production changes. Next isolate shooting
efficiency (two-point/three-point/free-throw conversion) conditional on
actual attempt counts, then compare a joint forward minutes × opportunity
× efficiency estimate against the existing points/three-point estimator.
Freeze all comparisons ahead of later slates; not a promotion claim.
