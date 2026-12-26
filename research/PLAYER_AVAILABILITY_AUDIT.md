# Player Availability V1 — data-quality audit (research only)

- Status: proposed audit, not a trained or calibrated model. No prospective evidence start yet.
- Objective: establish whether archived pregame information supports a reliable participation label before fitting probabilities.
- No changes to V1, M0–M5c, calibration, workflows, collectors, or paid API use.

## Full audit run (Oct 27 – Dec 8, 2026)

Output of `python player_availability_audit.py --start 2026-10-27 --end 2026-12-08`. It covers 43 dates and 144 games that have a consistent pre-tip execution record, which is not the full NBA schedule. Nov 3 has no execution file. Dec 8 has no box scores yet, so its outcomes are unknown. Every date has a valid snapshot; none was rejected.

**Timing coverage.** A snapshot taken at or before the cutoff and at most 24 hours old was available for:

| Horizon | Covered | Not covered |
|---|---:|---:|
| 60 min before tip | 37 (26%) | 107 |
| 15 min before tip | 47 (33%) | 97 |

All 37 games covered at 60 minutes use the same snapshot at both horizons, so the two horizons are not independent observations. Before Dec 8 the repository kept one overwritten daily file per date, and the per-scrape archive (PR #37) starts on Dec 8. These rates describe that older retention, not the archive.

**Identity.** Every injury row lacks a source team and player ID, so every resolved identity is a unique prior name (`PRIOR_UNIQUE_NAME`). The `SOURCE_ID`, `TEAM_CONFLICT` and `UNKNOWN_SOURCE_TEAM` paths never run on real data. Counted once per chosen snapshot, league-wide:
- 1,435 rows resolved.
- 681 excluded as `STALE_PRIOR_TEAM` (last appearance more than 30 days before), mostly long-term absences.
- 157 excluded as `NO_PRIOR_ID`.
- None excluded as ambiguous.

Unresolved rows have no team, so they cannot be attributed to a game. These counts therefore have a different basis from the per-game outcome counts below.

**Explicit outcomes.** Box files omit most inactive players, so a missing row stays unknown:

| 15 min before tip | Records | Played | DNP | Unknown | Labelled |
|---|---:|---:|---:|---:|---:|
| Out | 166 | 4 | 15 | 147 | 11% |
| Day-To-Day | 36 | 25 | 2 | 9 | 75% |

**Return date.** ESPN's `return_date` separates the two kinds of "Out" records:

| Out, 15 min before tip | Played | DNP | Unknown |
|---|---:|---:|---:|
| Return date after the game date | 0 | 14 | 144 |
| Return date on the game date | 4 | 1 | 3 |

All four Out records whose player then played had a same-day return date:

| Date | Player | Minutes |
|---|---|---:|
| Nov 25 | Brandon Williams | 13 |
| Nov 27 | Trendon Watford | 18 |
| Nov 27 | Dylan Harper | 24 |
| Nov 28 | T.J. McConnell | 12 |

So raw status alone mislabels returning players. `return_timing` is reported beside status and is never merged into it. These counts are small and selected: they are a data-quality finding, not a rate. The raw statuses are only Out and Day-To-Day; there are no Questionable, Doubtful or Probable rows.

## Audit definition

Run player_availability_audit.py against archived data only. For each game represented by a consistent archived pre-tip execution record, select the latest injury snapshot at or before 60 and 15 minutes before scheduled tip (maximum 24h old, same slate-date folder). Use the later of filename UTC write time and all row timestamps; reject missing/mismatched timestamps, and conflicting tied snapshots. An empty snapshot is not a clean roster.

Resolve injury source ID or a unique prior name to a prior player ID and last team using only appearances dated before the slate. Exclude, with separate reasons, stale (>30 calendar days), ambiguous (two teams on the last date), conflicting or unknown-source-team identities. A latest prior team is not proof of current roster membership. Explicitly distinguish raw Day-To-Day from Questionable and preserve source. Keep ESPN's estimated return date and report its timing relative to the game date (none, before, on, after, invalid) alongside the raw status. The final same-team, same-ID box row is used only as an outcome label; no row is UNKNOWN rather than DNP. Positive minutes count as PLAYED; an explicit non-playing box flag with no positive minutes is DNP. This is a listed-player audit, not a full rotation or roster census. Non-listed players are not assumed active.

The script reports daily source quality, timing coverage, identity resolution per chosen snapshot, games whose horizons share a snapshot, the labelled share per status, and counts stratified by horizon, raw status, return timing, source, identity resolution and outcome. `--rows-out` writes one CSV row per record (date, game, horizon, snapshot, player, ID, team, status, return date, outcome, box minutes) so anomalies can be traced. This is the only write. No probability is fitted. A same-day outcome may not resolve pregame identity. Counts at different horizons are separate observations of the same game and must not be pooled as independent evidence. Historical data and current identity inference can be incomplete; no prospective qualification or automatic promotion.

## Commands

```bash
python player_availability_audit.py --start 2026-10-27 --end 2026-12-08
python player_availability_audit.py --start 2026-10-27 --end 2026-12-08 --rows-out /tmp/availability_records.csv
python -m unittest discover -s tests -p test_player_availability_audit.py
```

Output is JSON to stdout. There is no network access, and nothing is written unless `--rows-out` is given; keep that file outside the repository. Fixtures cover timestamp leakage, archive names, tied snapshots, stale versus ambiguous identities, unknown source teams, return timing, explicit DNP, identity counted once per snapshot, the labelled share and read-only behavior. The full run above and the tests were executed in a repository checkout.

## Next gate

1. Done for Oct 27 – Dec 8 (above). Rerun once the per-scrape archive (from Dec 8) covers several weeks, and compare its coverage with the daily-file period.
2. Validate source team/ID extraction and obtain a trustworthy historical game-specific injury designation and pregame roster source. Do not convert absence from a list or missing box rows into negative labels.
3. Establish a complete eligible player-game cohort, with participation and starter labels. Freeze simple empirical status/participation baselines with smoothing, time-ordered train/holdout splits, Brier/log loss, calibration and date-block uncertainty; only then propose a learned challenger.
4. Keep all minutes challengers frozen. Any data ingestion or workflow changes require separate review and approval. No promotion based on this audit.
