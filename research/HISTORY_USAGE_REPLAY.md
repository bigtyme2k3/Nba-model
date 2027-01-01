# Historical first-absence usage residual (M2H)

## Hypothesis and frozen discovery rule

An individual player's prior with/without teammate history may better reflect
extra opportunity than a generic usage bump. This is a **retrospective
discovery experiment**, not a live capture or a prospective confirmation.
No V1 authority, no feature training, no additional API calls or schedules.
Keep M2U0 (unchanged baseline usage at M2 minutes) as the comparison reference
in shadow, not as an approved production replacement.

Use the trusted local `rotation_pair_profiles.py` producer from PR #79 with
the same full immutable commit as the archived replay. Extract the archive's
own processed game logs, forecast, unique stable-ID latest player profiles,
and most recent eligible immutable injury snapshot (filename upper bound
rounded up one second). Reject future/ambiguous snapshots. Validate producer
schema, cutoff, slate teams, support thresholds, no membership or availability
verification, and SHA-256 of all three inputs; record producer dependencies.
Do not substitute today's reconstructed logs or later injury reports.

Treat only newly OUT proxies with coherent prior donor ID/name/team and
6–42 projected baseline minutes as donors. Exclude uncertain/OUT recipients
and conflicting/duplicate identities; unlisted means unknown, not cleared.
Use first-observed nonappearance contrasts with at least 5 with and 3 without
positive-minute games, consistent finite rates/differences, prior only. For
with usage W, without usage N, baseline usage B, and support s=min(n_with,
n_without), calculate:

- If (N-W)(N-B) <= 0: residual zero (baseline already reflects the effect).
- Otherwise signed min(abs(N-W),abs(N-B)) times s/(s+5).
- Weight donor residuals by original projected donor minutes across all
  newly OUT proxies on that team, including zero for unsupported donors.
- Cap the resulting delta at +/- 0.0325 (half V1's existing 0.065 cap);
  restrict usage to 0.05–0.42, without forcing a baseline outside that range
  into it. All unsupported/ambiguous cases exactly fall back to M2U0.

Hold M2 minutes, trained artifact, team/market context and all rolling
features fixed; change only usage and its deterministic usage_pace interaction.
Record FGA, AST, REB, 3PA per-36 and usage share support; never inject those
historical count rates into rolling feature columns. First-observed absence is
a participation proxy, not a verified injury or causal treatment. Previous
archive V1 parity, result ID/team, fixed quotes and frozen M2 weight gates
remain unchanged. Reject latest invalid archive rather than falling back to
an older game snapshot. No parameters were selected from the results below.

## January 1 replay (Dec 28–31 slates)

Use the same 10 immutable archives and pinned result version listed in
[usage ablation](USAGE_PROP_REPLAY.md). All 10 had valid same-commit pair
evidence; Dec 26 still rejects on calibration artifact hash. Original replay
had 1,310/1,310 V1 parity, 1,270 graded forecasts over 19 games; all original
M1/M2/U0/M2U0 predictions, probabilities, row metadata and usage comparison
were exactly reproduced across all 10 reports.

254 unique played player-games: 180 had no newly OUT proxy, 47 lacked
supported first-absence evidence, 3 had uncertain/OUT report status, 1 had
baseline already reflecting the supported absence effect, and 23 received a
nonzero adjustment (9.1%). 35 supported donor/recipient observations each
for FGA, AST, REB, 3PA and usage share; repeated pairs may not be independent.
23 affected player-games over three slates, 115 forecast rows; 68 actual rounded
predictions changed. Mean signed usage adjustment +0.3193 percentage points
among affected player-games.

Mean absolute error (lower is better) on affected player-games:

| Target | M1 | M2 with V1 usage | M2U0 baseline usage | M2H prior-pair residual |
|---|---:|---:|---:|---:|
| PTS | 5.2657 | 5.0404 | 4.7374 | 4.8196 |
| REB | 1.8709 | 1.8726 | 1.8396 | 1.8457 |
| AST | 1.5922 | 1.6035 | 1.5730 | 1.5691 |
| THREES | 0.9630 | 0.9017 | 0.8861 | 0.8922 |
| PRA | 6.4709 | 6.6096 | 6.3917 | 6.4291 |

Whole matched sample (254 per stat): M2U0 → M2H PTS 4.8079→4.8153,
REB 1.8817→1.8823, AST 1.6099→1.6096, THREES 0.9848→0.9853,
PRA 6.1380→6.1413. No overall improvement. The new rule did not beat
baseline usage on four of five targets. The paired date-block uncertainty
for affected PTS is [-0.0917,+0.1883], for AST [-0.0118,+0.0067], and
PRA [-0.0233,+0.2083]. Only 3 affected dates, shared players/teams, selection
of historical discovery period, and correlated targets; intervals are
exploratory, not proof of superiority, safety or independent effects. Fixed-quote raw and
calibrated Brier also move in the unfavorable direction on four targets
and slightly improve for assists (13–20 priced rows per target).

## Validation and reproducibility

```bash
python research/history_usage_replay.py \
  --commit 6cc47ba2bc8e807e10b8a0637942bb0c1ddc563e --date 2026-12-28 \
  --results-box /local/result_player_box_2026-12-28.csv \
  --pair-producer /trusted/pr79/rotation_pair_profiles.py > /tmp/history-report.json
python research/history_usage_replay.py --aggregate /tmp/history-report-*.json
python -m unittest tests.test_history_usage_replay tests.test_usage_prop_replay
```

Only run on trusted local code and authenticated repository model archives
(existing pickle loading). 76 focused tests pass (53 minutes, 7 usage replay,
12 historical usage replay, 4 forecast diagnostics); PR #79's 26 rotation
tests pass. Prior archive results/inputs are not committed. Use separately
frozen prospective dates and at least the same 14 populated dates / 500
unique played player-game review threshold, explicitly track affected and
supported samples rather than treating all 500 as affected. Maintain the
usage ablation as the reference; continue data collection without tuning.
No promotion based on the present small sample.

Follow-up: [stat-specific opportunity residual](STAT_OPPORTUNITY_REPLAY.md)
tests per-36 count residuals independently of general usage, with FGA/3PA
direction gates for scoring, at unchanged M2U0 minutes and usage. Offline
discovery only; do not treat outputs as a trained attempts model.
