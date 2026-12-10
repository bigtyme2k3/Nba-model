# Official NBA injury ingestion V1 — offline pilot

Status: draft research infrastructure, not a calibrated availability model. Independent branch from main; PR #42's existing ESPN audit remains separate. No network fetching, scheduled collector, live feed change, V1/Minutes V2 change, or paid API access. No third-party raw data checked into the public repo.

## Verified source format (Dec 10, 2026)

Visually inspected official report pages and web text:
- [Nov 20 08:45 ET (7 pages)](https://official.nba.com/referee/injury/Injury-Report_2026-11-20_08_45AM.pdf): repeated report heading, page numbers, first-page columns, continued team/game context, multiline reason.
- [Nov 26 12:00 ET (2 pages)](https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-11-26_12_00PM.pdf): explicit NOT YET SUBMITTED teams for following-day games.
- [Dec 10 17:00 ET (8 pages)](https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-12-10_05_00PM.pdf): multiple dates, several explicit injury designations and report reasons, continuation pages.

The [NBA index](https://www.nba.com/players/injury-report) lists intraday reports. Availability of the complete historical archive and rights to redistribute report content remain unverified.

## Real-PDF validation (Dec 10, 2026)

All three reports above were downloaded from `ak-static.cms.nba.com` to a folder outside the repository and parsed end to end with pdfplumber 0.11.9 (the pinned version) and 0.11.10.

- **Word-spacing fix.** The PDFs contain no space characters. With pdfplumber's default `x_tolerance` (3), words merge ("GameDate", "ChicagoBulls", "Page1of8") and every report was rejected on page 1. The extractor now uses `x_tolerance=1.5` (`WORD_X_TOLERANCE`).
- **Results with the fix.** Listed players equal an independent count of status words in the status column. Multi-line reasons are joined (e.g. "Injury/Illness - Right Hamstring Strain; Left Ankle Sprain"). Name suffixes ("Holmes II", "Trent Jr.") and lowercase particles ("de Larrea") are kept. Report times convert with DST (Nov 20 08:45 ET → 13:45 UTC).

| Report | Pages | Players | By designation | Team groups |
|---|---:|---:|---|---|
| Nov 20, 08:45 ET | 7 | 95 | Out 76, Questionable 13, Probable 4, Doubtful 1, Available 1 | 18 listed, 12 not yet submitted |
| Nov 26, 12:00 ET | 2 | 0 | — | 22 not yet submitted |
| Dec 10, 17:00 ET | 8 | 123 | Out 99, Questionable 14, Available 7, Probable 2, Doubtful 1 | 26 listed (one Dec 11 game) |

Not yet validated on real inputs: the schedule join and roster identity, which need independently sourced schedule and roster files.

## Run locally

Use Python 3.11 and a local, lawfully obtained PDF. From repo root:

```bash
python -m pip install -r research/requirements-official-injury.txt
python -m research.official_injury_ingestion --pdf /outside/repo/report.pdf --url https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-12-10_05_00PM.pdf --schedule /outside/repo/schedule.csv
python -m unittest discover -s tests -p test_official_injury_ingestion.py -v
# Opt-in real-PDF regression (PDFs stay outside the repo, under their official file names):
NBA_INJURY_PDF_DIR=/outside/repo/pdfs python -m unittest discover -s tests -p test_official_injury_ingestion.py -v
```

Without `NBA_INJURY_PDF_DIR` the real-PDF tests are skipped, as in CI. With it, every `Injury-Report_*.pdf` in the folder must parse completely. Each report's player count must equal an independent count of status words in the status column, and the header must agree with the file name. The three hand-verified reports must also match the counts in the table above. Both tests fail with the old default spacing.

Schedule CSV fields: game_date (Eastern YYYY-MM-DD), matchup (AWAY@HOME NBA codes), tip_utc (offset-aware timestamp). Supply an independently sourced schedule, not a guessed AM/PM value or postgame participation list. Duplicate conflicting game times remain unmatched. Optional roster CSV fields: team (canonical full team or abbreviation), player (normal first-last display name), player_id (ESPN ID), observed_at_utc (actual as-of roster observation). The optional roster should contain complete, independently timestamped team snapshots, not same-game box outcomes. Optional --retrieved-at is the actual known download timestamp; omit if unknown. JSON is printed to stdout; no writes. Store any output outside the public repo until data rights are reviewed.

## Integrity and scope

- The report header and official source URL must agree; convert ET with DST and reject ambiguous wall times. Preserve report timestamp, known retrieval timestamp separately, content SHA-256, parser version and URL.
- Parse seven columns by page geometry and row rules, preserving date, time, matchup and team across pages. Reject unrecognized layouts, statuses, contradictory team/game contexts, duplicate names and incomplete pagination instead of guessing. Raw report clock is 12-hour without AM/PM; only a matching external schedule supplies a UTC tip.
- Keep explicit listed statuses distinct; keep NOT_YET_SUBMITTED and explicit no-listed-player markers separate. Missing group or player is unknown, not active. G League, rest, illness and other reasons remain raw.
- Name mapping is team-scoped and uses only the latest eligible roster observation at or before report time (maximum age 7 days). Unmatched, ambiguous or stale identities stay null. No outcome-based identity mapping. Name aliases, trades, future roster validation and NBA-to-ESPN crosswalk coverage remain open.
- Historical publication time does not prove a live observation was collected then. Output pregame flags and lead minutes are calculated against the supplied schedule; live use would require actual retrieval time as well. Schedule provenance and completeness remain a caller responsibility.
- Current seven-column layout is a hypothesis for the extractor, not a guarantee of compatibility with all years. Synthetic fixtures cover parsing semantics, a mocked multipage geometry and the word-spacing setting. The opt-in real-PDF regression above covers actual documents. No raw source copies are kept in tests or the repository.

## Review gate before archive scale-up

1. Done for the three real PDF documents above (counts, designations, groups, wrapped reasons; no row rejections). Re-run the opt-in regression on every new report layout before relying on it.
2. Pilot Nov 20, Nov 26 and Dec 10 historical reports with independently sourced schedules and rosters. Measure report coverage at T-60/T-15 using latest eligible report per game/team, keep repeated snapshots separate, and distinguish unmatched identities from absence.
3. Resolve archive source permissions and coverage, then design a bounded acquisition manifest and parser regression suite for multiple seasons. No bulk downloads yet.
4. Only after complete eligible cohort and independent labels exist, freeze availability baselines and chronological holdout. Do not train or promote from this pilot.

No evidence start is assigned; this is an ingestion prototype only.
