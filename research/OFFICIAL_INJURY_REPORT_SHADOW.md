# Offline official injury report layout prototype (V1 shadow)

- Preregistered / discovery: 2026-12-31 Eastern. Screenshot examples informed the layout. They are discovery only, not out-of-sample evidence. Base main commit: `00229c675a78a48b23a9a78f81ba1b5b19e47483`.
- Hypothesis: a team-scoped, publication-stamped report can expose gaps in a league-wide ESPN injury feed, especially missing team identity, unresolved availability and status changes.
- Boundary: **offline, manual, research only**. No fetching/polling official reports, scheduled jobs, Odds API use, publication, prediction, minutes redistribution, qualification, roster modification, or model override. Confirm rights/terms for intended use and local copies before using actual reports, especially in a betting-related system; publicly viewable is not permission to automate or redistribute. The repository contains only code and fictional fixtures.
- Data: local, text-based, complete and authorized report PDFs plus optional dated ESPN CSV/CSV.GZ. The document publication heading is interpreted as Eastern time, a layout assumption to confirm before prospective use. Per-game date and verbatim ET tip label are separate; the tip label does not identify AM/PM, so no pre-tip timing claim is made. No PDF-provided persistent player ID exists in this format.
- Frozen V1 layout: screenshot-derived seven column positions; row boundaries from horizontal rules covering the player/status/reason columns; carry date/matchup/team/previous injury reason through verified consecutive pages. Do not guess dates, teams, ambiguous names, missing pages, or unknown statuses. Require both listed matchup team sections; NOT YET SUBMITTED and explicit NONE remain separate, and absence of a scheduled matchup is not inferred to mean healthy. No injury report is claimed comprehensive without comparing to an independently authorized schedule.
- Comparison: same ISO slate date only. Exact normalized team/name matches are **not** ID-verified; unique unscoped names are candidates only; duplicates and other teams are ambiguous. Raw status, source scrape time, NBA heading and raw reason remain distinct. Map ESPN Day-To-Day to QUESTIONABLE for diagnostics only; absent records stay unknown. Differences do not establish an erroneous source because captures and definitions can differ.
- Benchmark: archived ESPN snapshots, no writes. Report counts missing team/player IDs and match quality; no claim of actual accuracy without identity resolution, schedule/source-time checks and postgame participation.
- Proposed validation gate (not yet qualified): after rights and actual local-PDF layout validation, review at least 7 distinct Eastern slates and 30 scheduled games prospectively, with paired pre-tip captures, full slate coverage checks, per-team reporting states, exact date/team/name/status extraction checks against original reports, player-ID mapping via separately validated roster evidence, and actual minutes/explicit inactive reasons. Count parse rejection, missing teams, identity coverage, false OUT/AVAILABLE conflicts, source delays and discrepancies; exclude post-tip captures from forecasting validation. Require zero known wrong-team/date/status assignments in the reviewed sample and manually investigate all disagreements before a separate production proposal. Do not treat a small sample with no errors as proof of perfect accuracy.
- Code: `research/official_injury_report_shadow.py`; fixture tests: `tests/test_official_injury_report_shadow.py`. Output is JSON to stdout, not a production artifact. `input_sha256` identifies exact PDF bytes. Optional dependencies deliberately isolated from production.
- Status: **prototype**, synthetic layout tests only; not integrated or promoted. Original PDF bytes were not supplied, so report coordinates, rule variants, heading/footer formats and all-page extraction have not been validated on actual league reports. Unsupported/scanned PDFs reject rather than use OCR inference. No paid subscription required for fixture work; future rights or source access may impose constraints.

## Local manual invocation

Run from the repository root:

```bash
python -m pip install -r research/requirements-injury-report.txt
python -m unittest discover -s tests -p 'test_official_injury_report_shadow.py' -v
python -m research.official_injury_report_shadow --pdf /local/authorized/report.pdf
python -m research.official_injury_report_shadow --pdf /local/authorized/report.pdf \
  --espn-csv /local/authorized/injury_snapshot.csv.gz --slate-date YYYY-MM-DD
```

The optional real-PDF round-trip tests create a fictional multi-page PDF in a temporary directory; they skip if PDF dependencies are absent. All pure layout/state/comparison tests run using the standard library. Do not save real reports or output in a public repo or redirect into production paths.

Next: obtain permission and a complete authorized source PDF if available; compare extracted rows manually before considering a separate shadow collection proposal. Existing main-branch reliability and final availability changes remain separate.
