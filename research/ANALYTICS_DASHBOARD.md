# Analytics dashboard (descriptive warehouse V1)

The sixth tab adds a separately fetched, dated historical snapshot. Today, Games,
Props, Results and Consistency retain their existing inputs and behavior. This
is not another model; no prediction, betting threshold, collector, training or
scheduled refresh is changed. The initial snapshot covers completed archived
games strictly before 2026-12-23, pinned to
`e15e1efa52d3fa23c8a6500bb40a010e3707fc16` (re-exported with injury-report
absences; profiles are unchanged from the first export at `edda43e`). Historical date filtering does not
prove first-observed/as-known availability; never use this snapshot as a
prospective feature set.

## Use
- Choose players or teams, season, phase, season/last-5/last-10 window,
  metric, and sample floors; search or select a team. Ranks and midrank
  numerical percentiles use the whole qualifying league cohort before search
  and team filters. Traded players are represented by team stint.
- Each metric displays its warehouse formula and exposes observed games and
  denominator exposure. Missing data remains missing, not zero. Estimates are
  labeled. Select a row for window comparisons and recent actual game logs;
  player detail includes season consistency measures.
- The teammate explorer compares games in which a recipient played and a
  donor explicitly played or had a DNP/zero-minute appearance. An unknown or
  absent roster record is not a DNP. Box scores often omit injured players;
  those games count as *without* only when the warehouse matched that day's
  OUT injury report to the donor (status code `O`), and the footnote states how
  many without games come from injury reports. Incomplete roster contexts are
  excluded.
  Rates pool actual known-stat minutes; team ratings pool team possessions.
  These are descriptive game-level splits, not shared-floor lineup on/off,
  causal injury effects, shrinkage, or W1 forecasts.

## Build / update
With a validated warehouse, generate a **new** output directory:
```sh
python research/export_analytics_dashboard.py --db /path/to/warehouse.sqlite --out /tmp/nba-analytics-data
```
After reviewing the coverage and provenance, explicitly stage the snapshot
at `docs/analytics-data/` on a review branch. A manifest and one gzip asset
per scope/season/phase allow the browser to load only the active selection.
Each partition must match its manifest identity: the top-level cutoff/source
commit for newly generated assets, or its explicit earlier cutoff/source commit
when a refresh verifies that all three partition payloads are unchanged. The client
does not silently substitute a stale or missing partition. Gzip decoding
requires a modern browser with DecompressionStream (recent Chrome/Edge,
Safari and Firefox); an unavailable snapshot has a separate retry/error state.

The dashboard builder still embeds only the tab's code/styles. The proposed
daily pipeline refresh runs **after** the existing successful daily commit and
push, using only the committed raw archive and the current Eastern date as
exclusive cutoff. No extra collector, API requests, workflow schedule, or
prediction changes are required. A new candidate is built in temporary storage,
checks SQLite integrity, current-season final coverage, previously published
games, played players and complete rosters, and compares new dated final scores
when available. Missing dated score files are not proof of no games. A failure
leaves the last published analytics data intact; the existing daily publication
has already finished. A legitimate historical correction which removes a game
or played observation requires manual review.

Unchanged partitions retain the original gzip bytes and per-partition archive
identity; all three scopes move together when a partition changes. An identical
export preserves even the old manifest, so a repeated run/no new observations
does not produce an Analytics commit. This avoids rewriting about 8 MB of
historical data every morning. Only docs/analytics-data is staged in the second
commit, and a competing push fails rather than overwrites the newer main branch.
Schema/catalog changes and new-season archive mapping (after June 2027) require
explicit review. Existing data collection and GitHub Pages deployment timing
still determine when new results actually appear.

For an offline dry run from a clean checkout, with a new output path:
```sh
python -m research.refresh_analytics_dashboard --source-commit "$(git rev-parse HEAD)" \
  --out /tmp/nba-analytics-candidate
```
This prepares files only, without altering the published data. Review the
printed coverage and injury reconciliation counts; never use a live daily
workflow just to test the helper. The review-only offline HTML is not the live slate.

## Local checks
```sh
python -m unittest discover -s tests -p 'test_export_analytics_dashboard.py'
node --check dashboard/analytics.js
node tests/test_analytics_client.cjs
```

