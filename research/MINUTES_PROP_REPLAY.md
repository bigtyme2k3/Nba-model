# M2 minutes: downstream fixed-input replay (research only)

**Decision / date:** 2026-12-29. Extend the previously frozen M2 rule (not a new model). Do not promote or tune it on the replay dates. No workflow, production prediction, qualification, bankroll, evidence, or paid API changes.

## Minutes evidence through December 28

Pinned source `9a83862e22ca6c6aa8f076b3dede0367fe6a0c73`; directly ran `minutes_v2_study.py --start 2026-12-09 --end 2026-12-28` with dated result boxes and execution reports. 18 populated prospective dates, 1,803 eligible matched player-games (Dec 9 and 24 had zero eligible rows). Same frozen weight 0.25; actual minutes only for grading.

| Minutes arm | MAE | Bias | Within 5 min |
|---|---:|---:|---:|
| M0 archived baseline | 4.2215 | -0.1023 | 68.16% |
| M1 V1 adjusted | 4.6677 | +2.1310 | 63.73% |
| M2 frozen 25% | 4.1375 | +0.4560 | 69.22% |

M2 reduces MAE vs M1 by 11.36%; paired whole-date bootstrap (2,000 draws, seed 20261209): M2–M1 -0.5301 min, 95% interval [-0.7445, -0.3602]; M2–M0 -0.0840 [-0.1312, -0.0467]. M2 improves opportunity-up MAE (n=1,037) from 5.0801 to 4.1853 and projected bench MAE (n=510) from 5.1300 to 4.5178. Starter MAE is 3.9306 vs baseline 3.9645 and V1 4.4521. Limited to retained matched execution players, not full rotation. On Dec 28 alone (57 players), M0 4.2333, M1 5.2579, M2 4.3553: M2 beats M1, not M0.

## What's new

`research/minutes_prop_replay.py` replays an immutable pre-tip commit using the exact saved prop model pickle, calibration artifact, prior player/team profiles, schedule context, archived dated offers and dated opportunity adjustment table. It extracts to a temporary directory; it never calls `run_pipeline`, collectors, training or publication. Run only trusted repository archives: the existing model artifact is a pickle. Use the repository's pinned requirements (CI uses Python 3.11). The sole optional `daily_runner.run_props` observer is not supplied by any live caller. It records no new production output and cannot affect the forecast's qualification or selection under default operation.

- Verify forecast date, generation and commit strictly before game tip, model artifact/family and calibration hashes, model training cutoff, prior profile dates, and dated unique adjustment identities. Missing archived files or incompatible pickles fail closed; current data/models are never substituted. This is the current code's reconstruction, not execution of arbitrary historical source. Exact V1 output parity is mandatory before admitting a row.
- M0 = archived baseline minutes; M1 = original estimator and actual feature row; M2 = archived baseline + 0.25 × (archived V1 adjusted − baseline). The rounded archived minutes endpoints preserve the frozen study definition (including its pre-fatigue baseline convention); reject mismatched model minutes. Replace only the final `minutes` feature, holding usage, opponent, rolling rates and other inputs fixed. Use the real estimator, not a linear stat rescaling. No availability clearing or eligibility promotion.
- Retain V1's fixed selected quote, side, line, price, residual sigma and original calibration. Require reproduced V1 stat projection, base/adjusted minutes and (if priced) all those quote/probability fields. Report excluded rows. Unpriced projections grade only stat MAE; pushes and missing probability rows are excluded from paired probability scores. Compute paired per-stat MAE, bias, raw/calibrated Brier and log loss and market benchmark, plus starter/bench/opportunity-up splits. Grade only unique matching played boxes from final scored games; DNP and ambiguous/unmatched rows stay excluded.
- `--aggregate` selects the latest whole archived game snapshot without looking at outcomes; duplicate latest input is ambiguous and excluded, no fallback when the latest game has no valid rows. Date-block MAE intervals vs M0 and M1; fewer than 2 dates are insufficient. Keep coverage and model family in review; no automatic promotion.

## First replay: December 28 (exploratory downstream check)

Exact pre-tip commit SHAs below: 285/285 original player-stat projections passed parity, 285 graded, 57 player-games, four games, 248 priced non-push rows. No replay/grading exclusions. Same archived model and calibration IDs for all three commits. Validation used Python 3.12, sklearn 1.3.2 (the pinned estimator version), numpy 1.26.0 and pandas 2.1.4 (2.1.0 cannot build here); exact archived parity confirmed despite the environment difference.

| Stat | n | M0 MAE | M1 MAE | M2 MAE | M2 vs M1 |
|---|---:|---:|---:|---:|---:|
| PTS | 57 | 5.0919 | 5.3782 | 5.2016 | -0.1766 |
| REB | 57 | 2.2437 | 2.2274 | 2.2440 | +0.0166 |
| AST | 57 | 1.7125 | 1.6974 | 1.7060 | +0.0086 |
| THREES | 57 | 0.9961 | 1.0274 | 1.0018 | -0.0256 |
| PRA | 57 | 6.7396 | 6.8630 | 6.8205 | -0.0425 |

M2 improves 3/5 stats vs V1, but only assists vs M0. Fixed quote raw Brier improves vs V1 in points (0.27705→0.26493), threes (0.29652→0.28523), PRA (0.25720→0.25490), worsens slightly in rebounds and assists. Calibrated Brier changes are tiny. One day cannot establish downstream benefit; this is reconstructed historical evidence, not a live prospective M2 record. The frozen minutes result does not on its own justify changing stat predictions.

## Reproduce (read-only)

With a checkout containing the commit objects (fetch specific Git commits if needed), existing final dated score and result CSVs, and compatible pinned model dependencies:

```bash
python minutes_v2_study.py --start 2026-12-09 --end 2026-12-28
for sha in 021c4038156c3d92fad01898328770006d58bab6 6cc47ba2bc8e807e10b8a0637942bb0c1ddc563e f62c2471095e960521a2e4b3e63bca8419ae29d4; do
  python research/minutes_prop_replay.py --commit "$sha" --date 2026-12-28 \
    --results-box data/raw/result_player_box_2026-12-28.csv > "/tmp/m2-$sha.json"
done
python research/minutes_prop_replay.py --aggregate /tmp/m2-*.json
python -m unittest discover -s tests -p test_minutes_prop_replay.py -v
```

## Review gate

Keep M2 in shadow. Extend exact pre-tip replay to at least 14 populated slates and 500 played unique player-games, report reconstruction coverage by date and model family, and review paired date-block per-stat MAE vs both controls plus calibration/market comparisons and subgroup bias. Investigate missing parity rather than substituting postgame inputs. No tuning on already observed dates and no live change without independent review and explicit owner approval. An isolated minutes-only experiment holding already-redistributed usage fixed does not validate simultaneous usage redistribution changes.

## January 1 continuation

The [fixed-input usage ablation](USAGE_PROP_REPLAY.md) reuses the exact
archived replay and separately tests baseline usage at both original and
frozen M2 minutes. On four completed discovery slates, the primary 113
changed-usage player-games favored retaining original profile usage over the
V1 usage bump in all five targets at fixed M2 minutes. No current or
prospective superiority claim; both experiments remain in shadow.
