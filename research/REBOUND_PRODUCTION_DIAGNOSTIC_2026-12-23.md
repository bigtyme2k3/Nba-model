# Rebound production diagnostic — through 2026-12-23

**Status:** exploratory, read-only archive study; no change to production predictions, qualification, calibration, thresholds, collection, publication, or API use. Analysis date 2026-12-24. Archive snapshot `0a56fa193d2f7f3d8d126704565964fb36e1a123`. This is a diagnostic, not a new model or an extension of the separate [rebound fade protocol](REBOUND_FADE_RESEARCH.md).

## Sample and selection

- Read the 57 dated execution JSON files under `data/tracking/execution_daily/` between Oct 27 and Dec 23. Select the latest timestamp strictly before recorded commence time per Eastern date, normalized game, player, stat. Select before joining actuals; exclude conflicting same-snapshot projections or minute values. Five stats: PTS, REB, AST, THREES, PRA. Empty dates and unverifiable early timestamps are not backfilled.
- Join normalized away/home team and player identity against the ESPN consolidated season player-box CSV `data/raw/espn_current_player_box_2026.csv` (through Dec 22) plus `data/raw/result_player_box_2026-12-23.csv`. Exclude duplicate identities, unresolved actuals, and DNP/zero-minute records. Box-derived actuals are used for grading, not selecting forecasts. Consolidated data can include subsequent scoring corrections; prior feature tests below use earlier game dates, not a historical as-of snapshot of corrections.
- 14,501 selected player-stat rows, 14,270 matched, 108 missing/ambiguous and 123 DNP/zero-minute. 3,076 rebound rows on 38 dates from Nov 10–Dec 23; all have positive forecast minutes and known baseline minutes. The sample is retained priced execution rows, not all NBA player-games. No inference about unobserved rows or unpriced lines.
- 12 archived grades differ from the consolidated box actuals, including two rebound rows. The corresponding dated raw boxes agree with the archived grade, suggesting source-version differences. Excluding the two rebound mismatches leaves n=3,074, V1 MAE 2.1225, bias −0.0137, scaled M2 MAE 2.1266; conclusion unchanged. No grading edits.

## Minutes and rate decomposition

Let P be archived projected rebounds, M projected minutes, A actual minutes, R actual rebounds, and B baseline minutes. Then:

`P - R = P/M × (M - A) + (P/M × A - R)`.

The first term represents minutes error at the forecast's implied production rate, and the second is residual error conditional on observed minutes. These are algebraic components, not identified causal contributions. Actual-minute rescaling is hindsight only; M2 rescaling holds rate constant and is not a model rerun.

| Group | n | V1 MAE | V1 bias | Minutes bias | Minutes component | Rate residual |
|---|---:|---:|---:|---:|---:|---:|
| Overall | 3076 | 2.1229 | -0.0124 | +1.8004 | +0.2663 | -0.2787 |
| Projected boost > 0.5 min | 1682 | 2.1083 | -0.0123 | +3.0782 | +0.4494 | -0.4617 |
| Other / unchanged | 1394 | 2.1405 | -0.0125 | +0.2586 | +0.0453 | -0.0578 |
| Centers (box position) | 483 | 2.8537 | -0.4899 | +0.9499 | +0.2542 | -0.7441 |
| Forwards (box position) | 1143 | 2.2412 | -0.1841 | +2.0754 | +0.3235 | -0.5076 |
| Guards (box position) | 1450 | 1.7862 | +0.2820 | +1.8670 | +0.2252 | +0.0568 |

Overall V1 projection mean 5.0897 vs observed 5.1021. Rescaling to actual minutes yields MAE 1.9377; paired MAE change −0.1852 (95% date-block interval [−0.2143, −0.1542]). Rescaling to baseline minutes yields MAE 2.1395; frozen M2 (B + 0.25 × (M−B)) yields MAE 2.1270, paired change +0.0041 [−0.0073, +0.0156]. Mean conditional rate residual −0.2787 [−0.3655, −0.1998]. The apparent unbiased overall projection is cancellation, not evidence that both components are calibrated.

| Stat | n | V1 MAE | M2-scaled MAE | Actual-minute MAE |
|---|---:|---:|---:|---:|
| PTS | 3264 | 5.1397 | 5.0682 | 4.3391 |
| REB | 3076 | 2.1229 | 2.1270 | 1.9377 |
| AST | 2556 | 1.7221 | 1.7183 | 1.6469 |
| THREES | 2645 | 1.1745 | 1.1691 | 1.1011 |
| PRA | 2729 | 6.4615 | 6.4710 | 5.2760 |

M2 rebound sensitivity: early Nov 10–Dec 8 n=1703, MAE 2.1554 → 2.1598; Dec 9–23 n=1373, 2.0825 → 2.0862. Dec 9 is an existing M2 prospective boundary, not a prospective boundary for the newly explored rebound subgroups. Published selected-side Brier on 3,076 settled rebound rows: 0.24746; market 0.24746; raw model 0.26499. Published equals market to 1e-6 on 92.88% of rows. There is no demonstrated probability improvement from this analysis.

## Prior production benchmark

Compare the pooled rebounds/minute of up to 10 strictly earlier played games for the same player/team, minimum 5 games and 100 observed minutes; multiply by identical V1 minutes to isolate a rate comparator. Also combine with frozen M2 minutes as a sensitivity; no training, feature fitting or tuning.

| Sample | n | V1 MAE | Prior rate × V1 min | Prior rate × M2 min |
|---|---:|---:|---:|---:|
| All comparable | 3019 | 2.1268 | 2.1848 | 2.1067 |
| Nov 10–Dec 8 | 1682 | 2.1547 | 2.2042 | 2.1290 |
| Dec 9–23 | 1337 | 2.0916 | 2.1604 | 2.0788 |
| V1 implied rate > 120% of prior rate | 275 | 1.5757 | 1.4548 | 1.4505 |
| V1 rate 80–120% of prior rate | 2271 | 2.1663 | 2.1976 | 2.1522 |
| V1 rate < 80% of prior rate | 473 | 2.2577 | 2.5476 | 2.2700 |

Overall prior-rate-only difference +0.0580 [0.0209, 0.0944]. Prior rate × M2 versus V1 −0.0201 [−0.0486, +0.0044]. High implied rate subgroup prior-rate-only difference −0.1209 [−0.2173, −0.0300]; existing V1 bias +0.4783. Exploratory threshold and subgroup, not a frozen intervention; regression to mean/selection may contribute. Do not replace all production rates.

## Shot volume and teammate context

Exploratory missed field-goal exposure proxy: sum both teams' played-row FGA−FGM, normalize by team observed minutes to 48-minute pace (240/team-minutes); require >=5 played players, valid unique player IDs and FGA/FGM, known rebounds, team-minute total 230–310. Reference expectation is sum of each team's own mean missed FGs per 48 across its preceding five valid team games. This is a crude team-level baseline and not true individual rebound chances, possession data, live-ball missed FT counts, or on-floor tracking.

| Actual combined miss volume vs prior baseline | n | V1 bias | Residual after actual minutes |
|---|---:|---:|---:|
| At least 10 fewer | 462 | +0.7267 | +0.4389 |
| Within 10 | 2146 | +0.0057 | -0.2635 |
| At least 10 more | 468 | -0.8248 | -1.0568 |

This relation is ex-post; use only expected missed-shot volume from completed prior games if later constructing a pregame feature. The existing [advanced metric warehouse](ADVANCED_METRICS_WAREHOUSE.md) has better-reconciled box opportunity estimates; reuse its definitions rather than inventing tracking data. Existing `prop_features.py` uses pace, positional opponent defensive rating, roll5 rebound counts, and minutes, but has no explicit rebound opportunity input in the baseline list. The observed relationship does not establish incremental predictive value.

Teammate context: for each forecast choose the same-team prior top rebounder other than recipient, ranked by total rebounds across past ten team games, minimum 5 played and 100 min. Determine observed status from the recipient game box: positive minutes WITH, explicit DNP or known zero-minute WITHOUT, missing/ambiguous UNKNOWN. 2,778 WITH (MAE 2.1032); 56 WITHOUT (MAE 2.8411); 242 omitted UNKNOWN. Only one same player/team/donor pair has >=3 WITH and >=3 WITHOUT rows (9 and 5 respectively). Unpaired groups differ in composition and are too sparse for any redistribution conclusion. Do not infer absence from missing rows; reconcile verified dated injury reports with box evidence using existing Analytics architecture.

## Uncertainty and disposition

Paired day-block bootstrap (4,000 draws; deterministic 32-bit LCG seed 20261224, multiplier 1664525, increment 1013904223, whole slate dates resampled with replacement; percentile endpoints) used for descriptive paired MAE and bias comparisons. All newly selected groups are exploratory and dependent within game/date. No cherry-picked discovery rows or simulated bets entered the production ledger.

Next: keep a read-only prospective record of prior-only expected missed-FG opportunities and implied rate deviations by position, same-team recent exposure, and resolved absence status. Compare against unchanged V1 using identical player-game snapshots; freeze feature definitions before collecting unseen slates. Require coverage, paired MAE by stat, probability calibration/market comparator, and date-block uncertainty before proposing any production feature change. A full frozen model replay is still outstanding; these computations are rescaling/directional diagnostics only. No paid source required.
