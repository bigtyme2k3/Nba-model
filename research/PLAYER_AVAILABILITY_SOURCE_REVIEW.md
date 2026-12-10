# Player Availability V1 — source review and validation (research only)

Review date: December 8, 2026 (Eastern slate date). Companion to [the audit protocol](PLAYER_AVAILABILITY_AUDIT.md). No production changes, paid calls, downloaded archives or fitted probabilities.

## Coverage of retained ESPN files

An earlier hand inspection of nine selected dates has been replaced by the full script run. See [the audit protocol](PLAYER_AVAILABILITY_AUDIT.md#full-audit-run-oct-27--dec-8-2026) for its results. In summary:
- 144 execution games over Oct 27 – Dec 8.
- A timely snapshot by 60 minutes before tip for 37 games (26%), and by 15 minutes for 47 (33%).
- No source team or player ID in any row; raw statuses are only Out and Day-To-Day.
- ESPN's `return_date` separates "Out" records that are expected back that day from the rest.

These rates describe the overwritten daily files kept before the per-scrape archive (PR #37, from Dec 8). They do not measure the archive's reliability.

## Source verification

The claims in this section come from the original author's review. They were not re-verified in the repository checkout that ran the audit, which made no network calls to these sources.

- [Official NBA injury report, 2026-27](https://www.nba.com/players/injury-report): reporting deadlines and continual updates.
- [Official NBA PDF, Nov 20 2026 at 08:45 AM ET](https://official.nba.com/referee/injury/Injury-Report_2026-11-20_08_45AM.pdf): inspected actual document, including page 1 image. It contains game date/time, matchup, team, player name (surname first), status and reason, and a report header timestamp. Player IDs are not provided. Distinguish injury, rest, G League assignment, suspension and other reasons. Do not infer an unlisted player is active. Two additional guessed historical PDF URLs could not be retrieved in this review; archive coverage is not verified.
- [nbainjuries](https://github.com/mxufc29/nbainjuries): MIT-licensed parser code, documentation describes archived hourly/15-minute official reports since 2021-22. Java/tabula dependency and report layout changes need testing. The code license does not establish a license to republish NBA data.
- [llimllib/nba_data dictionary](https://github.com/llimllib/nba_data/blob/main/docs/DATA_DICTIONARY.md): documents official report coverage from Dec 2018 and publication cadence changes. Its pipeline describes sampling near tip, not a guarantee that every horizon was retained. Verify actual file coverage, timestamps, identifier mappings and applicable data rights before use; no third-party data copied into this repository.

Recommendation: pilot direct official NBA PDFs locally, using a separately reviewed parser (nbainjuries is a candidate). Keep ESPN as a distinct supplementary source. Do not silently replace the live feed or assume access/redistribution rights.

## Proposed ingestion contract (not implemented)

One observation per source, report snapshot, scheduled game, team and listed player. Preserve source URL, original header time, report timezone (America/New_York; convert with DST), retrieval UTC time, content hash, parser version, original status/name/reason, game date, scheduled tip, matchup, team, mapped ESPN player ID and identity confidence. Separate historical report publication time from actual current retrieval time; a historical replay is not a recorded live observation. Reject missing or ambiguous header timestamps, unmatched games, conflicting team/identity, and reports after the requested cutoff. Check multi-page continuation rows, repeated headers, suffixes, accents, not-yet-submitted teams, empty reports, trades and two-way players. Keep original and normalized fields. A missing record or missing team report is unknown, not active. No use of same-game results to resolve pregame identities.

Pilot on selected 2026-27 dates before attempting 2021-22 onward. Measure expected game/team coverage per horizon, report age, status distribution, identity join rate, explicit outcome coverage and unknown counts. Build the pregame roster cohort from independently timestamped roster/transaction evidence; do not use the outcome box roster to define the cohort. A confirmed inactive list or explicit DNP can provide a negative participation label, a missing box row alone cannot. Keep historical source data outside the public repository pending rights review.

## Validation

- CI (NBA Architecture Validation) passed on PR #42, most recently at commit 863b55a. It compiles Python, runs dashboard checks, discovers all unittest tests and imports core pipeline modules.
- The full historical audit (Oct 27 – Dec 8) and `tests/test_player_availability_audit.py` were run in a repository checkout; see the audit protocol for results.
- Official-report parsing and historical archive coverage remain unverified. This is not a production promotion or a merge authorization.

Next: validate the official-report source and parser on a small pilot, plus a roster pilot. Then preregister availability probability baselines and the holdout method. Keep M2/M3/M5-lite/M5b/M5c unchanged.
