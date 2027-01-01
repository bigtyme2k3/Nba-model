# Offline official injury report layout prototype (V1 shadow)

- Preregistered / discovery: 2026-12-31 Eastern. Screenshot examples informed the layout. They are discovery only, not out-of-sample evidence. Base main commit: `00229c675a78a48b23a9a78f81ba1b5b19e47483`.
- Hypothesis: a team-scoped, publication-stamped report can expose gaps in a league-wide ESPN injury feed, especially missing team identity, unresolved availability and status changes.
- Boundary: **offline, manual, research only**. No fetching/polling official reports, scheduled jobs, Odds API use, publication, prediction, minutes redistribution, qualification, roster modification, or model override. Confirm rights/terms for intended use and local copies before using actual reports, especially in a betting-related system; publicly viewable is not permission to automate or redistribute. The repository contains only code and fictional fixtures.
- Data: local, text-based, complete and authorized report PDFs plus optional dated ESPN CSV/CSV.GZ. The document publication heading is interpreted as Eastern time, a layout assumption to confirm before prospective use. Per-game date and verbatim ET tip label are separate; the tip label does not identify AM/PM, so no pre-tip timing claim is made. No PDF-provided persistent player ID exists in this format.
- Frozen V1 layout: screenshot-derived seven column positions; row boundaries from horizontal rules covering the player/status/reason columns (including contiguous same-height per-cell segments); 1-point PDF word gap tolerance to preserve tightly positioned words; carry date/matchup/team/previous injury reason through verified consecutive pages. Do not guess dates, teams, ambiguous names, missing pages, or unknown statuses. Require both listed matchup team sections; NOT YET SUBMITTED and explicit NONE remain separate, and absence of a scheduled matchup is not inferred to mean healthy. No injury report is claimed comprehensive without comparing to an independently authorized schedule.
- Comparison: same ISO slate date only. Exact normalized team/name matches are **not** ID-verified; unique unscoped names are candidates only; duplicates and other teams are ambiguous. Raw status, source scrape time, NBA heading and raw reason remain distinct. Map ESPN Day-To-Day to QUESTIONABLE for diagnostics only; absent records stay unknown. Differences do not establish an erroneous source because captures and definitions can differ.
- Benchmark: archived ESPN snapshots, no writes. Report counts missing team/player IDs and match quality; no claim of actual accuracy without identity resolution, schedule/source-time checks and postgame participation.
- Proposed validation gate (not yet qualified): after rights and actual local-PDF layout validation, review at least 7 distinct Eastern slates and 30 scheduled games prospectively, with paired pre-tip captures, full slate coverage checks, per-team reporting states, exact date/team/name/status extraction checks against original reports, player-ID mapping via separately validated roster evidence, and actual minutes/explicit inactive reasons. Count parse rejection, missing teams, identity coverage, false OUT/AVAILABLE conflicts, source delays and discrepancies; exclude post-tip captures from forecasting validation. Require zero known wrong-team/date/status assignments in the reviewed sample and manually investigate all disagreements before a separate production proposal. Do not treat a small sample with no errors as proof of perfect accuracy.
- Code: `research/official_injury_report_shadow.py`; fixture tests: `tests/test_official_injury_report_shadow.py`. Output is JSON to stdout, not a production artifact. `input_sha256` identifies exact PDF bytes. Optional dependencies deliberately isolated from production.
- Status: **prototype**, synthetic tests plus one complete locally supplied original report; not integrated or promoted. The supplied 9-page report exposed tight geometric word spacing and per-cell segmented row rules. Both were corrected and independent fixed-layout Poppler text extraction agreed on 136/136 player rows (including date, tip label, matchup, team, printed name, status, reason and page) and 30/30 team sections. This demonstrates extraction fidelity for one report, not verified medical status, identity, schedule completeness or forward predictive performance. The real PDF and derived row data are not committed. Unsupported/scanned PDFs reject rather than use OCR inference. No paid subscription required for fixture work; future rights or source access may impose constraints.

## Local manual invocation

Run from the repository root:

```bash
python -m pip install -r research/requirements-injury-report.txt
python -m unittest discover -s tests -p 'test_official_injury_report_shadow.py' -v
python -m research.official_injury_report_shadow --pdf /local/authorized/report.pdf
python -m research.official_injury_report_shadow --pdf /local/authorized/report.pdf \
  --espn-csv /local/authorized/injury_snapshot.csv.gz --slate-date YYYY-MM-DD
```

The optional PDF round-trip tests create fictional multi-page PDFs in a temporary directory (including tight spaces, segmented rules and cross-page wrapped reasons); they skip if PDF dependencies are absent. All pure layout/state/comparison tests run using the standard library. Do not save real reports or output in a public repo or redirect into production paths.

## Player identity audit (offline extension)

`research/official_injury_identity_shadow.py` produces a separate advisory JSON report. It accepts the original local report plus either/both existing local ESPN box data and an independently sourced roster snapshot. No ID is inserted into the parsed injury report or model data.

- Use only rows explicitly tagged `source=espn_api` from the current season, with a strictly earlier Eastern game date than both the report's publication date and target game date. Current-season raw player boxes include players listed DNP and are preferred over the filtered processed player logs. A DNP box listing is identity history, not verified medical availability or proof of participation. Historical files may have been reconstructed after the fact; the date filter is not knowledge-time provenance.
- Match normalized full name (including suffix) and exact canonical team. Preserve ESPN athlete identifiers as strings in the explicit `ESPN_ATHLETE` namespace; NBA player IDs are different and must not be interchanged. For historical candidates require one unique ID for the normalized name and a unique latest name/team matching the report. A newer other-team appearance, ambiguous IDs or contradictory latest names/teams are unresolved; do not fall back to an older team. For review only, display candidates with latest box date <=21 days before the exclusive cutoff as recent; older candidates are stale. This is an engineering display assumption, not a calibrated threshold or a production gate.
- A locally authorized roster snapshot must be one coherent CSV with header `snapshot_at,team,player,player_id,id_namespace,source`, timezone-aware timestamp not after the report and at most 24 hours earlier, explicit namespace `ESPN_ATHLETE`, nonempty provenance, canonical team, full name, and positive integer-string ID. Reject stale/future/mixed snapshots and malformed fields. Exact team/name matches require one row and one identity occurrence across the snapshot; conflicting historical name ID rejects the join. A prior other-team box with the same ID may coexist with a later roster match (possible trade). Cross-team duplicate IDs and same-team name collisions remain unresolved. Do not infer a missing player is healthy, infer tomorrow's membership, or claim current roster authenticity/completeness based only on the provided file. All output remains `current_membership_verified: false`, `model_override: false`. The 24-hour cap is a conservative research assumption.
- Original-report discovery check: the authorized local original report had 136 entries. Existing current-season raw ESPN boxes yielded 118 unique name/team historical ID candidates (90 recent, 28 stale under the display rule; 18 unresolved), compared with 115 from processed logs alone. No authentic dated complete roster snapshot was available, so zero current memberships were verified. Do not treat this as prospective validation. Actual player rows and source PDFs are not committed.
- Invocations (read-only, JSON to stdout):

```bash
python -m research.official_injury_identity_shadow --pdf /local/authorized/report.pdf \
  --player-logs data/raw/espn_current_player_box_2026.csv
python -m research.official_injury_identity_shadow --pdf /local/authorized/report.pdf \
  --player-logs data/processed/player_logs.csv --roster-snapshot /local/authorized/roster.csv
python -m unittest discover -s tests -p 'test_official_injury*shadow.py' -v
```

The optional roster field contract is a local interchange schema, not a claim that a provider already offers this format. No automated roster fetching is introduced.

Next: confirm rights for intended use before any live collection; obtain a dated authorized ESPN roster snapshot and validate exact identity coverage, check additional original reports and an independent schedule before considering a separate shadow collection proposal. Existing main-branch reliability and final availability changes remain separate.

## Phase 3 continuation — participation and coverage replay (2027-01-01 ET)

The new `research/official_injury_participation_shadow.py` cross-checks one report slate against archived final scores, raw ESPN result boxes, strictly prior-date ESPN identity history, and the game prediction ledger. It also diagnoses identity field completeness separately from transport health. It does not call providers or change the live health indicator, the existing injury feed, roster, minutes, forecasts, ledgers, or any workflow.

- **Coverage:** compare exact Eastern date and canonical away/home matchup with the independently recorded score-file games; retain missing/extra matches and each report team's submission state. Matching score files does not authenticate the schedule or verify each team's injury coverage.
- **Timing:** use only ledger tips whose prediction generation and recording timestamps are ordered and whose observation predates the scheduled tip and is at/before the report publication. Conflicting prior archived tips and missing tips remain unknown. Publication before the *scheduled* tip is not proof of pre-tip acquisition, actual game start time, or prospective forecast access. At/after scheduled tip reports are excluded from the pre-tip discrepancy cohort.
- **Identity and participation:** same exact score event, team and normalized full name; if a unique prior ESPN ID exists, require that ID too. Ambiguous historical identities, name/ID collisions, wrong-source/side/abbreviation rows and duplicate event player IDs cannot clear a match. A postgame-only exact name/team match is a separate retrospective candidate. Positive finite minutes plus explicit non-DNP indicates PLAYED; explicit DNP plus blank or zero minutes indicates DNP_EXPLICIT; all other cases, including an omitted player, stay UNKNOWN. DNP does not establish an injury or a reason; AVAILABLE is not a guarantee of playing. An OUT/PLAYED discrepancy in the before-scheduled-tip cohort requires review, not a conclusion that the source was wrong. Never treat postgame evidence as a pregame roster or upgrade a historical candidate to verified membership.
- **Feed completeness:** count missing/unknown teams, missing/invalid ESPN ID fields and rows with both identity fields and a normalized name. Count scheduled teams with any team-scoped row, not inferred submission coverage. Field presence alone never verifies identity. An empty feed remains unknown, and `INCOMPLETE` remains distinct from successful retrieval. These are advisory diagnostics; no live gate change.

Manual offline replay (copy the dated, authorized local inputs outside production paths):

```bash
python -m research.official_injury_participation_shadow \
  --pdf /local/authorized/report.pdf --slate-date 2026-12-31 \
  --history /local/espn_current_player_box_2026.csv \
  --scores /local/scores_2026-12-31.csv \
  --boxes /local/result_player_box_2026-12-31.csv \
  --game-ledger /local/nba_game_predictions.jsonl \
  --injury-feed /local/injuries_2026-12-31.csv
python -m unittest discover -s tests -p 'test_official_injury*shadow.py' -v
```

Discovery replay using the previously supplied nine-page December 31 7:30 p.m. ET PDF and main evidence pinned at `8ea9fbb4bcd06249f3eba9c50d8873114781dc72`:

| Diagnostic | Result |
| --- | --- |
| Dec 31 report and final score games matched | 9/9 |
| Dec 31 report team sections listed | 18/18 |
| Dec 31 listed player rows | 95 |
| Games before archived scheduled tip / at or after | 3 / 6 |
| All listed rows corroborated by prior ESPN ID in exact final box | 21/95 |
| All listed rows: PLAYED / DNP_EXPLICIT / UNKNOWN | 11 / 10 / 74 |
| Before-scheduled-tip cohort: rows / PLAYED / DNP_EXPLICIT / UNKNOWN | 29 / 4 / 6 / 19 |
| Before-scheduled-tip OUT: explicit DNP / unknown / played | 3 / 19 / 0 |
| Verified pre-tip roster memberships | 0 |
| Dec 31 daily ESPN injury feed missing team and ID fields | 123/123; 0/18 scheduled teams with scoped rows |
| Jan 1 daily ESPN injury feed missing team and ID fields | 126/126; 0/12 scheduled teams with scoped rows (morning prediction slate) |

The Jan 1 report has 12 sections across six games, including four NOT_YET_SUBMITTED teams; no Jan 1 participation grade was attempted. The 21 postgame identity corroborations are retrospective and come from the same ESPN ID namespace as the prior history, not independent roster verification. Most OUT players were omitted from result boxes; 19 of 22 pre-scheduled-tip OUT records could not be graded. Zero observed OUT/PLAYED conflicts in this small incomplete sample is not a validated false-OUT rate. Original report, derived records and local replay outputs are not committed. 60 focused official-injury tests and 16 final-availability regression tests passed locally.

**Next gate:** acquire separately authorized dated roster snapshots and earlier official reports with known acquisition timestamps; preserve status changes and compare multiple slates before considering any minutes replay based on this input. Do not turn the retrospective score/box comparison into a pre-tip feature.
