# Player Availability V1 — data-quality audit (research only)

- Status: proposed audit, not a trained or calibrated model. No prospective evidence start yet.
- Objective: establish whether archived pregame information supports a reliable participation label before fitting probabilities.
- No changes to V1, M0–M5c, calibration, workflows, collectors, or paid API use.

## Initial discovery (six selected historical slates)

A read-only inspection of daily injury CSVs, execution game times and final player boxes for Nov 24, Nov 27 and Dec 4–7, 2026 found 566 league-wide injury rows: 473 Out and 93 Day-To-Day. All 566 lacked both source team and player ID. No explicit Questionable, Doubtful or Probable raw status was present in this sample. The daily file was timestamped before scheduled tip in 14 of 29 games represented in the execution data (not a full schedule census). A preliminary outcome-name match yielded 11 pre-tip records, including three OUT records associated with positive minutes. This is only a warning about feed semantics, timing, identity and selected box coverage; it is not a rate estimate, or output of the new audit script.

## Audit definition

Run player_availability_audit.py against archived data only. For each game represented by a consistent archived pre-tip execution record, select the latest injury snapshot at or before 60 and 15 minutes before scheduled tip (maximum 24h old, same slate-date folder). Use the later of filename UTC write time and all row timestamps; reject missing/mismatched timestamps, and conflicting tied snapshots. An empty snapshot is not a clean roster.

Resolve injury source ID or a unique prior name to a prior player ID and last team using only appearances dated before the slate. Exclude stale (>30 calendar days), ambiguous or conflicting identities. A latest prior team is not proof of current roster membership. Explicitly distinguish raw Day-To-Day from Questionable and preserve source. The final same-team, same-ID box row is used only as an outcome label; no row is UNKNOWN rather than DNP. Positive minutes count as PLAYED; an explicit non-playing box flag with no positive minutes is DNP. This is a listed-player audit, not a full rotation or roster census. Non-listed players are not assumed active.

The script reports daily source quality, timing coverage and counts stratified by horizon, raw status, source, identity resolution and outcome. No probability is fitted. A same-day outcome may not resolve pregame identity. Counts at different horizons are separate observations of the same game and must not be pooled as independent evidence. Historical data and current identity inference can be incomplete; no prospective qualification or automatic promotion.

## Commands

```bash
python player_availability_audit.py --start 2026-10-27 --end 2026-12-07
python -m unittest discover -s tests -p test_player_availability_audit.py
```

Output is JSON to stdout. No network access or writes. Fixtures cover timestamp leakage, identity ambiguity, raw status, explicit DNP and end-to-end read-only behavior. Full repository execution and tests still require verification in a checkout.

## Next gate

1. Run full audit and measure coverage at each horizon and unresolved labels, including explicit roster/identity gaps.
2. Validate source team/ID extraction and obtain a trustworthy historical game-specific injury designation and pregame roster source. Do not convert absence from a list or missing box rows into negative labels.
3. Establish a complete eligible player-game cohort, with participation and starter labels. Freeze simple empirical status/participation baselines with smoothing, time-ordered train/holdout splits, Brier/log loss, calibration and date-block uncertainty; only then propose a learned challenger.
4. Keep all minutes challengers frozen. Any data ingestion or workflow changes require separate review and approval. No promotion based on the six-date discovery sample.
