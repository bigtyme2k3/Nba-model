# Assists per minute challenger — shadow discovery, not deployed

## Existing work and hypothesis
The existing [V2](../v2/README.md) already estimates assist chances, conversion
and teammate-absence effects from reconstructed lineups. This is **not** a second
implementation of those features. It is an independent, interpretable box-score
control to test whether the simpler product of assists per minute and projected
minutes can match V1, the existing V2 projection, or the sportsbook line.
The December 15 projection error audit (#52) found that points errors respond
to minutes corrections much more than assists. It is a diagnostic, not a
promotion recommendation.

## Frozen design and evidence boundaries
- Source snapshot `9b05ceb66547e0543b2a0e1daaf24bc352c555a3`. Discovery covers
  Nov 16–Dec 14, 2026 (27 populated dates); all dates through Dec 16 are excluded
  from future-date evaluation, including Dec 15 already inspected in other reports.
  The clean V1 epoch and family are explicit CLI parameters. One immutable priced
  BET/PASS row per slate, matchup, player and AST market; ambiguous keys, non-binary
  grades, non-pregame timestamps, unverified prices and final box/grade mismatches
  excluded. No change to forecast/quote history.
- Retrieve final results from dated box and final score CSVs, with final game/team
  consistency and player-ID uniqueness checks. Resolve names and team entirely
  from lagged history before target result joining. A transfer or ambiguous name
  fails closed. Dates at least two calendar days before the earlier of forecast generation
  (Eastern date) and slate are used to mitigate prior-night scoring delay. Dated final archives do **not**
  preserve each earlier publication timestamp or revision, so this is a lagged
  historical replay, not proof of availability at each historical forecast time.
- Rate = sum of assists / sum of minutes over last 10 same-team appearances, min
  five games and 100 minutes. Projection = rate × archived V1 minutes
  (`rate_v1_minutes`) and rate × archived M2 minutes (`rate_m2`).
  M2 = base + 0.25 × (adjusted − base), using the fixed M2 study formula, not
  modifying or promoting its prospective study.
- Role variant `role_m2`: use the share of same-role prior appearances, shrink
  role-specific rate toward overall rate with 120 pseudo-minutes. Roles
  STARTER/BENCH use only explicit prior starter flags; otherwise overall.
  This is a proxy, not a true ball-handling measurement.
- The vacancy variant `vacancy_m2`: archived V1 `vacancy_sources` identifies
  recorded OUT donors (not an independent injury verification). Within the
  recipient's same-team prior games, use the donor's explicit DNP vs played
  box rows. Missing/ambiguous donor is unknown, not absent. Require 60 recipient
  minutes on both sides and unique donor identity; damp the difference by
  min(split minutes)/(min(split minutes)+180), average donor changes, and cap
  to ±20% of role rate. No estimate for unsupported donors. This comparison
  is observational; does not prove usage redistribution causality.
- Metric: MAE, RMSE, signed bias vs final AST, same-row V1/V2 and sportsbook
  line. Line is a threshold, not necessarily market expectation. V2 complete-case
  subset reported separately. Probability diagnostic uses half-point lines only,
  Poisson count model at each challenger mean, recorded side, common rows with
  archived raw/published/market probabilities; report Brier and log loss (clipped
  1–99%). Poisson is not fitted or calibrated, may misrepresent dispersion.
- Date-block paired bootstrap, 2,000 draws, seed 20261216. Early vs later
  80/20 chronological block is an exploratory split (no optimization); prior
  audits covered those outcomes, so not truly unseen validation. No paid API
  use or new workflows, model changes or live output.

## Discovery results (same 1,730 rows)

1,839 candidate records; 80 were not binary graded, 28 lacked sufficient
lagged history, 1 prior-team mismatch. All 1,730 included had existing V2
predictions and raw/market probability fields. 713 recorded vacancy metadata,
only 120 had usable explicit donor splits (16.8% of recorded).

| Arm | All-date MAE | Later six dates MAE | All-date Brier | All-date log loss |
| --- | ---: | ---: | ---: | ---: |
| V1 | 1.7485 | 1.7580 | 0.26725 (raw) | 0.73725 (raw) |
| Existing V2 | 1.7192 | 1.7015 | not scored | not scored |
| Sportsbook | 1.6890 | 1.6691 | 0.24453 | 0.68211 |
| Rate × V1 minutes | 1.7522 | 1.7660 | 0.26049 | 0.71934 |
| Rate × M2 minutes | 1.7182 | 1.7448 | 0.25649 | 0.70963 |
| Role × M2 minutes | 1.7201 | 1.7529 | 0.25692 | 0.71143 |
| Vacancy × M2 minutes | 1.7232 | 1.7548 | 0.25729 | 0.71247 |

Later block Dec 8–14: 408 rows. Rate-M2 minus V1 paired MAE difference
−0.0303 [−0.0539, −0.0076] overall; −0.0132 [−0.0507, +0.0488] later.
Rate-M2 vs V2 overall −0.0010 [−0.0188, +0.0175], later **+0.0433**
[+0.0142, +0.0690]. Rate-M2 vs sportsbook line overall +0.0291
[−0.0015, +0.0582]. Raw Poisson rate-M2 vs market Brier difference
+0.01196 [+0.00532, +0.01819] (worse); log loss +0.02752
[+0.01251, +0.04173]. Published V1 equals market on the common sample.
The supported vacancy subgroup worsens from role-only MAE 1.8759 to 1.9206.
No evidence to adopt role/vacancy adjustments or alter any probability.

## Future-date research plan and review gate
Select `rate_m2` as the simple control after discovery, freeze the formulas
above from Dec 17. The other arms remain diagnostic; do not retune using later
dates. Treat an offline future-date replay as a date-separated check, **not**
as recorded, timestamp-certified shadow forecasts. To claim prospective
evidence, capture the challenger predictions with verified available prior
inputs before tip in a separate shadow artifact; that workflow is not enabled
or proposed for merge here. At least 14 populated untouched dates and 500
eligible AST observations, improved paired MAE vs V1, V2 and lines with
date-cluster uncertainty excluding zero, nonregressing market probability
Brier/log loss, comparable coverage and independent review are required before
a promotion proposal. This is not betting edge confirmation. If a new
candidate is built, freeze it separately on an unseen period.

Outcome: useful negative control; the simple rate-M2 control is competitive
with V2 in aggregate but loses to V2 on the later block and to the market on
probability. Improve coverage of genuine passing chances and teammate
availability using the existing V2 infrastructure rather than stacking more
box-score adjustments. No production or calibrator changes.

## Reproduce
```bash
python research/assists_rate_shadow.py --start 2026-11-16 --end 2026-12-14 \
  --epoch NBA_V1_CLEAN_2026-10-27 \
  --family 705947d1fed79a1a9f1ae95ec678d0e35882864f55a099b90638ecd0831542ff
python -m unittest discover -s tests -p test_assists_rate_shadow.py
```
Outputs JSON to stdout; no live artifacts. Discovery numbers refer to the
source snapshot above, as later reconciliations can revise archived grades.
