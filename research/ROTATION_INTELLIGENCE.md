# Rotation intelligence (R0 / R1) — Stage 1 of the development roadmap

- **Owner / version / proposed freeze:** repository owner, v0.1, 2026-12-30 ET.
- **Input snapshot for initial replay:** `0848c95924c1d9f4f0e773ffcc70c99a70bfafd9`.
- **Purpose:** improve statistical prediction accuracy, not optimize betting or decision thresholds.
- **Status:** proposed, offline research only; not qualified/approved or live-captured.

## Scope and hypothesis

Our V1 donor weights use position, rotation role, minutes and stability. M2 shrinks V1's
adjustment; that does not identify individual replacement patterns. Test whether prior
box-score co-absence associations improve allocation with an identical conservative budget.
The data cannot identify a player's actual substitution counterpart: `nonappearance` is not
an official OUT designation or even positive evidence the donor was on the active roster.
This is a conditional minutes proxy, not a causal injury estimate or a new production model.

Research references (methodology only; no external data or code imported):
[role similarity](https://arxiv.org/abs/2611.34688),
[substitution networks](https://pubmed.ncbi.nlm.nih.gov/36895098/),
[rotation data dictionary](https://github.com/llimllib/nba_data/blob/main/docs/DATA_DICTIONARY.md),
[pbpstats](https://github.com/dblackrun/pbpstats).
Actual substitution data would need a separate coverage, permission and compatibility review.

## Frozen design

- Team-game history: existing `data/processed/player_logs.csv`, positive played minutes only,
  strictly before the Eastern slate date, latest 120 calendar days. Within team, use the last
  30 team games for paired contrasts, latest 10 for participation. Keep only unique player IDs
  and one team-game per day with at least five played rows and total minutes within four of a
  legal game duration (240 + 25 per overtime); invalid games never count as observed absences.
- Resolve a player's current same-team stint from prior appearances after the last other-team
  appearance, restrict comparisons to dates on or after the later of donor and recipient stint
  starts. Profiles must map uniquely to historical normalized name and stable ESPN ID; reject
  duplicate aliases, ambiguous same-day teams and trades with mismatched IDs at grading.
  Match actual box teams by normalized full names, not provider abbreviations (e.g. GS vs GSW).
- Contrast: recipient played in both cohorts; at least five games with donor playing and three
  valid regulation team games with donor not appearing. Raw lift = mean recipient minutes
  without donor minus mean with donor. Shrink by `min(n_with,n_without)/(min(n_with,n_without)+5)`.
  No smoothing with future data. No lineup/position-level causal claim; other absences confound it.
- Snapshot: use the structural study's latest archived pre-forecast injury snapshot and exact
  original forecast time. For archive filenames truncated to seconds, use the next second as
  conservative availability bound; require it no later than forecast. Dated injury rows must
  have valid source timestamp no later than that bound. Ambiguous/conflicting status, ID,
  team or date cannot donate or receive. Blank team/ID is accepted only on unique prior name-ID
  resolution; unlisted players remain unknown; recent participation is a proxy, not clearance.
  Archived December scrape rows have blank team fields; this experiment reconstructs
  team identity from prior appearances, never claims team-verified report completeness.
- Pool contains prior-day identifiable players appearing in the last ten team games; need at
  least eight valid history games, latest game valid, at least eight pool players and coverage of
  all latest-game IDs. No speculative minutes for QUESTIONABLE/DOUBTFUL/conflict statuses.
- Donor only if explicitly OUT in selected report, played previous team game, baseline >=6.
  No donation for prolonged absences, unverified statuses or ordinary nonappearances today.
- Budget: participation `p=1` for players in the previous valid team game, otherwise share of
  valid games in recent ten. Estimate `B=sum(p * baseline)` across pool players not explicitly
  OUT (including uncertain players conservatively). Request
  `min(max(0,240-B), .25*sum(new_OUT_donor_baselines))`. This is an **inferred** rotation deficit,
  not a hard 240 budget or confirmed full roster. If no donor or positive gap, no additions.
- R0 distributes budget to recent recipient pool (explicitly available/probable or unlisted,
  not OUT, questionable, doubtful or conflict) proportional to `p * max(0,40-baseline)`;
  cap additions at headroom; redistribute capped excess until no room remains.
- R1 changes only weights: multiply R0 weight by `clip(1+effect/4,.5,2)`, effect is the
  donor-baseline-weighted average shrunken lift across **all** new donors; missing pair contributes
  zero. Prevent additive double counting of multiple OUT donors. Same capped waterfill, same
  budget; no pair support => R0 == R1. R0 and R1 add reconstructed deltas to same M0 baseline
  (archived for prop cohort, reconstructed for full played rotation), capped against the row's
  original headroom. Existing baseline above 40 is not lowered.

## Evaluation and review gate

- Discovery: Dec 12–29, 2026 only. Dec 30 excluded (freeze date). Proposed post-freeze
  start Dec 31; no use as confirmation unless rules are frozen before that slate, otherwise move
  start forward. Offline replay, not separately recorded live predictions. Do not mix periods.
- Primary: archived matched prop players who played; one player-game, not five stat rows.
  Secondary: actual played rotation with prior profiles (not a complete roster or DNP test).
  Match all models on same eligible ID/team rows; original M0/M1/M2 and structural M3/M5/M5b/M5c
  controls preserved. Full rotation M1 is reconstructed. Regulation and overtime separate.
- Metrics: MAE, RMSE, bias, within 3/5 minutes; paired whole-date bootstrap intervals for R1
  against each control; report no-positive-budget, positive-budget, changed-allocation,
  starter and bench samples. Count exclusions and candidate team-state coverage (not unique games).
- Review only after >=14 populated post-freeze dates, >=500 eligible regulation prop player-games
  and >=100 actual changed-allocation prop rows; require R1 beats R0 and M2 on comparable data
  with paired date-block intervals excluding zero, check M0 and other challengers, no material
  bias or role degradation, compare full rotation, and separately verify downstream prop accuracy.
  Sparse pair coverage or ambiguous results are evidence to retain M2, not to relax gates.
- Historical box scores in current repository may contain later revisions; prior dates are strict
  but first-observed historical versions are not guaranteed. Availability-conditioned evaluation
  omits DNPs and is not an availability model. No live confidence/edge claims.

## Reproduce (stdout only, no paid calls)

```bash
python rotation_intelligence_study.py --start 2026-12-12 --end 2026-12-29
python -m unittest discover -s tests -p 'test_rotation_intelligence_study.py'
python -m unittest discover -s tests -p 'test_minutes_structural_study.py'
```

## Development roadmap

1. **Rotation intelligence**: this isolated prototype; validate co-absence pairs, activation
   coverage, R0/R1 incremental lift. Direct substitution-stint features remain deferred.
2. **Availability reliability**: independent pre-tip evidence coverage and explicit source/team
   statuses; distinguish source failures from delayed or omitted schedules. No automatic changes.
3. **Minutes → props**: continue exact archived minutes-only downstream replay (PR #78); test
   promising challengers on unchanged models, no retiming or promotion.
4. **Blowout/uncertainty**: prior-only score-margin residuals and role-dependent minutes
   variability; measure calibration and interval coverage before adding dependencies.
5. **Independent game benchmarks**: use independently validated pregame forecasts on matched
   games, verify source rights and timestamps; do not mix with market evidence.

All phases preserve V1 authority boundaries and use existing data wherever possible. No new
subscription, schedule, external collector, model-family change or production merge implied.

## Initial discovery result (2026-12-30, pinned input commit above)

17 populated dates, Dec 12–29 inclusive (Dec 24 no eligible rows). Of the original 1,738
prop and 2,910 played-rotation rows, 9 combined were excluded by the stricter unique
stable-ID/full-team grading join. 1,689 regulation prop rows (48 overtime), 2,830 regulation
played-rotation rows (72 overtime); cohorts overlap and must not be summed as independent evidence.
The first diagnostic exposed provider abbreviation differences (WSH/WAS, GS/GSW, NY/NYK,
UTAH/UTA, NO/NOP, SA/SAS). Full-name matching reinstated 900 cohort observations previously
excluded by the flawed abbreviation join; no production resolver changed. Replay all results below
with the corrected join.

| Model | Prop minutes MAE (n=1689) | Played-rotation MAE (n=2830) |
|---|---:|---:|
| M0 | 4.2316 | 4.6607 |
| M1 | 4.7017 | 5.1470 |
| M2 | 4.1451 | 4.5958 |
| M3 | 4.3984 | 4.7552 |
| M5 | 4.2932 | 4.8089 |
| M5b | 4.1805 | 4.5558 |
| M5c | 4.1827 | 4.5358 |
| R0 | 4.2029 | 4.6073 |
| R1 | 4.2019 | 4.6064 |

270 team/snapshot states: 180 no new OUT donor, 90 with eligible new donors; 62 with positive
budget, 32 with changed recipient weights. Both arms applied the same aggregate state allocations
(to floating-point tolerance). On 363 regulation prop rows in positive-budget states, M2/R0/R1
MAE 4.6346/4.7050/4.7008. On 176 changed-weight regulation prop rows across 14 dates, M2/R0/R1
4.7408/4.7715/4.7628. R1 minus R0 paired MAE difference on all prop rows −0.00091
(95% whole-date bootstrap interval [−0.00455, +0.00257]); R1 minus M2 +0.05681
([+0.02227, +0.09842]). On changed-weight rows R1 minus R0 −0.00875 ([−0.03953, +0.02632]).
No clear incremental signal, M2 better on this matched prop cohort; M5c better on broad played
rotation. No tuning or promotion. Subsequent dates should be a separate replay, not a
continuation of this discovery sample. This is **not** exact downstream stat replay evidence.
