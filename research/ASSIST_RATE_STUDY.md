# Assist production-rate challenger (research only)

- **Version and preregistration:** AST_RATE_M2_V1, December 19, 2026. First untouched slate: December 20, 2026. Base repository revision: `17fa6fd9b1c1792e847fda41926c6511e71822c4`.
- **Objective:** improve numerical assists prediction accuracy, not betting decisions. Separate the effects of predicted minutes from a recent observed assists-per-minute rate.
- **Discovery:** December 9–18, 2026 is exploratory and permanently excluded from prospective confirmation.

## Frozen rule

Use the latest valid, pre-tip V1 player snapshot and the Minutes V2 M2 forecast (baseline + 0.25 × (V1-adjusted minutes − baseline)). For the same player ID/team, pool assists and minutes over up to the last ten played games with Eastern game date strictly earlier than the target slate: rate = sum(AST) / sum(minutes). Require at least five played games and 100 total minutes. Use M2 × rate as the candidate. No tuning on prospective dates.

Compare on identical eligible player-games:

1. Archived V1 assists projection.
2. M2 minutes × archived V1 implied assists per minute.
3. Unadjusted baseline minutes × prior-only pooled assists rate.
4. M2 minutes × prior-only pooled assists rate (candidate).

Only the actual box score's identity is used to link the archived matchup/player to its prior player ID and team; actual assists/minutes grade the forecast and cannot enter the rate or the predicted minutes. Same-day and future data are excluded from the history calculation. Do not count DNPs as zero-minute or zero-assist forecasts. This is conditional on playing, not full-rotation accuracy. Use exact archived pre-tip timestamps and fail closed on ambiguous results, stale/incomplete input, conflicting latest forecast fields and insufficient prior history. A stale history file cannot be used to grade a later slate. This chronological replay is not evidence that independent prospectively published forecasts existed, and later archive corrections may differ from information actually available before tip.

## Discovery check (not confirmation)

The frozen calculation was replayed on the existing archived evidence of the base revision. All four arms use 689 matched assist projections across nine populated dates.

| Arm | MAE | Bias (predicted − actual) | RMSE |
| --- | ---: | ---: | ---: |
| Archived V1 | 1.7255 | −0.0244 | 2.2832 |
| M2 × V1 implied rate | 1.7215 | −0.1697 | 2.3091 |
| Baseline × prior rate | 1.6639 | +0.0253 | 2.2323 |
| M2 × prior rate | 1.6670 | +0.0805 | 2.2287 |

M2 × prior rate improves MAE versus V1 by 3.39% but is 0.19% worse than baseline × prior rate. Its paired date-block 95% intervals for MAE difference are [−0.0952, −0.0212] vs V1 and [−0.0023, +0.0107] vs baseline × prior rate. Nine dates are a small dependent sample, and the category was selected from these results. They are not confirmatory.

## Prospective review gate

At least 14 populated dates and 500 eligible assist forecasts from dates beginning 2026-12-20. For review (not promotion), require at least 1% relative MAE improvement over every control, paired whole-slate date-block 95% intervals strictly below zero against all controls (2,000 draws, seed 20261219), and no worse RMSE against any control. Report bias, opportunity-up, starter and bench splits, coverage and any missing/stale input. The 1% materiality threshold is a frozen research review convention, not a production threshold or statistical guarantee. Failure or insufficient evidence means HOLD; extend collection without tuning and do not auto-promote.

## Run from a pinned checkout

Only read the current-season final box archive and dated final results / execution snapshots. Use an explicit completed end date; choose the applicable complete current-season archive path with `--history` if the default changes. Print JSON only; no collectors, Odds API, model fitting, writes, picks, probability calibration, workflow, or publication changes.

```bash
python research/assist_rate_study.py --start 2026-12-09 --end 2026-12-18 --discovery
python research/assist_rate_study.py --start 2026-12-20 --end 2026-12-31
python -m unittest discover -s tests -p test_assist_rate_study.py -v
```

Any date used must have final evidence; a future or uncollected date has no eligible rows. Keep live artifacts and first-observed evidence immutable. Owner review and explicit approval are required before any change to actual production forecasts. Status: **research only, prospective results pending**.
