# Player Availability V1 — source review and validation (research only)

Review date: December 8, 2026 (Eastern slate date). Companion to [the audit protocol](PLAYER_AVAILABILITY_AUDIT.md). No production changes, paid calls, downloaded archives or fitted probabilities.

## Expanded discovery: retained ESPN daily files

Read-only inspection of `data/raw/injuries_<date>.csv` and `data/tracking/execution_daily/<date>.json`. Deduplicate game labels with a parseable scheduled tip and an archived execution/prediction timestamp strictly before tip. For each game compare scheduled tip to the maximum row scraped_at of the retained daily file. Coverage at a horizon means the file was available by that cutoff, not that a fresh scrape actually happened then. The 24-hour freshness bound is relative to the cutoff. This is a selected nine-date sample and only execution-represented games, not the full NBA schedule or the new script's complete output. It does not inspect compressed snapshot history.

| Eastern date | Injury rows | Execution games | Before tip | By T-60 | By T-15 |
|---|---:|---:|---:|---:|---:|
| 2026-10-27 | 95 | 0 | 0 | 0 | 0 |
| 2026-11-10 | 90 | 1 | 1 | 0 | 1 |
| 2026-11-20 | 108 | 9 | 3 | 3 | 3 |
| 2026-11-24 | 94 | 3 | 1 | 1 | 1 |
| 2026-11-27 | 100 | 11 | 10 | 6 | 7 |
| 2026-12-04 | 100 | 2 | 1 | 1 | 1 |
| 2026-12-05 | 90 | 2 | 1 | 1 | 1 |
| 2026-12-06 | 90 | 7 | 1 | 1 | 1 |
| 2026-12-07 | 92 | 4 | 0 | 0 | 0 |
| Total | 859 | 39 | 18 | 13 | 15 |

All 859 injury rows lacked a source team and player ID. Raw statuses: 713 Out, 146 Day-To-Day. These are repeated league report rows, not 859 unique players or player-games. No explicit Questionable, Doubtful, Probable or Available rows in the sampled files. Oct 27 had no qualifying execution game in the inspected file. The 60-minute and 15-minute coverage rates are 33.3% and 38.5%, respectively. This historical limitation predates the new per-scrape archive; do not infer current archive reliability.

## Source verification

- [Official NBA injury report, 2026-27](https://www.nba.com/players/injury-report): reporting deadlines and continual updates.
- [Official NBA PDF, Nov 20 2026 at 08:45 AM ET](https://official.nba.com/referee/injury/Injury-Report_2026-11-20_08_45AM.pdf): inspected actual document, including page 1 image. It contains game date/time, matchup, team, player name (surname first), status and reason, and a report header timestamp. Player IDs are not provided. Distinguish injury, rest, G League assignment, suspension and other reasons. Do not infer an unlisted player is active. Two additional guessed historical PDF URLs could not be retrieved in this review; archive coverage is not verified.
- [nbainjuries](https://github.com/mxufc29/nbainjuries): MIT-licensed parser code, documentation describes archived hourly/15-minute official reports since 2021-22. Java/tabula dependency and report layout changes need testing. The code license does not establish a license to republish NBA data.
- [llimllib/nba_data dictionary](https://github.com/llimllib/nba_data/blob/main/docs/DATA_DICTIONARY.md): documents official report coverage from Dec 2018 and publication cadence changes. Its pipeline describes sampling near tip, not a guarantee that every horizon was retained. Verify actual file coverage, timestamps, identifier mappings and applicable data rights before use; no third-party data copied into this repository.

Recommendation: pilot direct official NBA PDFs locally, using a separately reviewed parser (nbainjuries is a candidate). Keep ESPN as a distinct supplementary source. Do not silently replace the live feed or assume access/redistribution rights.

## Proposed ingestion contract (not implemented)

One observation per source, report snapshot, scheduled game, team and listed player. Preserve source URL, original header time, report timezone (America/New_York; convert with DST), retrieval UTC time, content hash, parser version, original status/name/reason, game date, scheduled tip, matchup, team, mapped ESPN player ID and identity confidence. Separate historical report publication time from actual current retrieval time; a historical replay is not a recorded live observation. Reject missing or ambiguous header timestamps, unmatched games, conflicting team/identity, and reports after the requested cutoff. Check multi-page continuation rows, repeated headers, suffixes, accents, not-yet-submitted teams, empty reports, trades and two-way players. Keep original and normalized fields. A missing record or missing team report is unknown, not active. No use of same-game results to resolve pregame identities.

Pilot on selected 2026-27 dates before attempting 2021-22 onward. Measure expected game/team coverage per horizon, report age, status distribution, identity join rate, explicit outcome coverage and unknown counts. Build the pregame roster cohort from independently timestamped roster/transaction evidence; do not use the outcome box roster to define the cohort. A confirmed inactive list or explicit DNP can provide a negative participation label, a missing box row alone cannot. Keep historical source data outside the public repository pending rights review.

## Validation

GitHub Actions [NBA Architecture Validation run 48212700217](https://github.com/bigtyme2k3/Nba-model/actions/runs/48212700217) succeeded at PR #42 code head `72fcb2794b162e4679bcf477d126e4a240f40ce9`. The workflow compiles Python, runs dashboard checks, discovers all unittest tests and imports core pipeline modules. This is verified CI status, not an independent local test run or a full historical audit. Local checkout could not resolve github.com; full historical join and official parser execution remain unverified. No production promotion or merge authorization.

Next: run the full audit in a checkout, validate source/parser and roster pilot, then preregister availability probability baselines and holdout methodology. Keep M2/M3/M5-lite/M5b/M5c unchanged.
