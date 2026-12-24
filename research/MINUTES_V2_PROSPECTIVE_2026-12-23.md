# Minutes V2: prospective evidence through 2026-12-23

Date: 2026-12-24. Read-only independent replay of the existing frozen M2 candidate, not a new model or activation recommendation. Archive snapshot: main 0a56fa193d2f7f3d8d126704565964fb36e1a123.

## Method
- 2026-12-09–2026-12-23 inclusive; 14 populated prospective slate dates (Dec 9 had no games), 1,440 eligible played, matched player-games in retained pre-tip execution records.
- Use dated `data/tracking/execution_daily/YYYY-MM-DD.json` and `data/raw/result_player_box_YYYY-MM-DD.csv`; normalized game/player identity, latest eligible pre-tip snapshot, deduplication, finite and bounded base/projected minutes, positive actual minutes.
- Frozen weight 0.25 fixed before prospective window: candidate = base + 0.25 × (V1 adjusted − base). No tuning; actual minutes only for grading. Independent reconstruction of the existing study, not a direct execution of its CLI.
- Existing study reproduction command: `python minutes_v2_study.py --start 2026-12-09 --end 2026-12-23`.
- Paired date-block bootstrap: 2,000 draws, seed 20261209; interval is candidate MAE minus control MAE.

| Projection | n | MAE | Bias | RMSE | Within 5 min |
| --- | ---: | ---: | ---: | ---: | ---: |
| Unadjusted baseline | 1440 | 4.2190 | -0.1202 | 5.6127 | 68.06% |
| Frozen M2 | 1440 | 4.1515 | +0.4141 | 5.5568 | 68.96% |
| Current V1 adjusted | 1440 | 4.6351 | +2.0169 | 6.1658 | 64.03% |

M2 minus baseline MAE: -0.0675, 95% interval [-0.1010, -0.0424]. M2 minus V1 MAE: -0.4836, interval [-0.7093, -0.3166]. Both comparisons favored M2 in all 2,000 draws. Relative MAE reduction vs V1: 10.4%.

| Prospective subgroup | n | Baseline MAE | M2 MAE | V1 MAE | Baseline bias | M2 bias | V1 bias |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Opportunity-up (V1 > base + 0.01) | 833 | 4.3306 | 4.2123 | 5.0280 | -0.6917 | +0.2589 | +3.1108 |
| Projected starter | 961 | 3.9986 | 3.9624 | 4.4356 | +0.3008 | +0.7627 | +2.1482 |
| Projected bench | 406 | 4.6951 | 4.5711 | 5.1251 | -1.0222 | -0.3265 | +1.7606 |

The broader Nov 24–Dec 23 diagnostic (not exclusively prospective) has 2,522 matched player-games: baseline MAE 4.1408, V1 MAE 4.5091; V1 bias +1.818. In opportunity-up (n=1,362), V1 bias +3.0766.

## Downstream directional sensitivity only
Archived stat projection × (M2 minutes / V1 minutes), for retained priced executions with valid denominator and observed stat. This is not a model rerun, probability replay, or promotion gate; it assumes constant per-minute production and does not account for nonlinear feature effects. Results are mixed.

| Stat | n | Archived MAE | Rescaled MAE |
| --- | ---: | ---: | ---: |
| PTS | 1437 | 5.1107 | 5.0761 |
| REB | 1373 | 2.0816 | 2.0852 |
| AST | 1165 | 1.6836 | 1.6848 |
| 3PM | 1175 | 1.1563 | 1.1533 |
| PRA | 1215 | 6.5199 | 6.5859 |

## Decision
The existing study's minimum 14 slates / 500 player-games is satisfied. Retain M2 in shadow mode until a full archived player-projection and probability replay checks stat-specific MAE, calibration, subgroup performance and coverage on unchanged inputs. The sample is restricted to retained priced player-game executions, not full team rotations. Preserve baseline and V1 comparators; no model weights, thresholds, publication, collection, API calls, or workflows changed.
