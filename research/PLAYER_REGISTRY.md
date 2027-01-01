# Shared player registry (offline advisory v1)

Date: 2027-01-01 Eastern. Base main: `8ea9fbb4bcd06249f3eba9c50d8873114781dc72`.
Goal: recover missing player IDs and team assignments without treating successful
injury retrieval or historical membership as verified current availability.

## Inputs and decisions

- `player_registry.py` is a reusable name/ESPN-ID lookup plus read-only injury-row
  enrichment CLI. It accepts the same raw ESPN current-season player boxes used
  by the model and optional prior-season hoopR **ESPN** athlete boxes (see
  `collect_stats.py`'s explicitly named ESPN source datasets). Uses exact
  normalized full names; suffixes remain significant. All identifiers stay
  strings in the ESPN_ATHLETE namespace, not NBA IDs. Known All-Star exhibition
  teams and blank hoopR non-player placeholders are excluded. Unknown team
  codes, corrupt IDs and ambiguous IDs/teams are never guessed.
- A historical lookup selects the latest strictly prior Eastern game date.
  Box-listed DNP is allowed for historical identity only. The display bands
  RECENT_HISTORY (21 days) and STALE_HISTORY are research labels, not calibrated
  membership or decision gates. Historical data may be reconstructed; capture
  knowledge-time is unverified.
- Optional operator-reviewed evidence CSV columns:
  `kind,observed_at,effective_at,team,previous_team,player,player_id,id_namespace,source`.
  Optional `roster_status` is verbatim roster status, not injury availability.
  ROSTER is a positive listing observed at its effective time, accepted for up to
  24 hours; TRANSACTION includes two distinct teams and its announcement/effective
  time, accepted for up to seven days. These caps are conservative engineering
  assumptions. Both require an explicit offset and source; observed time may
  never precede effective time or lie after the audit cutoff. Team-only evidence
  can combine with an independently known historical ID, but never invents an ID.
  Prefer the newest eligible team assertion over an older box; reject conflicting
  same-time teams, IDs, raw asserted team/ID, or inconsistent transfer predecessor.
  A newer or same-date conflicting box cannot be overwritten by older evidence.
- Optional local ESPN roster JSON bundle: one object with `captures` array;
  each element has `team_id, observed_at, source, payload`. Payload must have
  matching season-end-year metadata and a nonempty flat `athletes` array of
  unique IDs and display/full names (optionally `status.name`). Team mapping
  is explicit and checked against the payload's team ID if present. Source
  association/authenticity is not authenticated by the adapter. See third-party
  [documented ESPN roster shape](https://py.sportsdataverse.org/docs/nba/reference/site/team).
  No endpoint call is made; confirm authorization and actual schema before
  automating refresh. Partial listings are not league-wide roster coverage.
- The registry is indexed by normalized player name, with ESPN IDs retained for
  aliases. Separate fields describe ID and team evidence, date, source, optional
  roster status, and prior team. Output preserves original injury rows and appends
  candidates in a separate identity object. No raw mutations, no silently
  inferred availability, no model changes. Audit cutoff must be on the same
  Eastern slate, and every injury scrape must be at or before it.
- This is a local and reusable implementation, not an installed daily collector
  or verified registry feed. Do not publish third-party roster captures or
  extracted source records without authority. No new paid subscription, scheduled
  workflow, health gate, model, minute adjustment, or wager authority.

## Manual usage

```bash
python -m player_registry --slate-date 2027-01-01 --as-of 2027-01-01T13:00:00-05:00 \
  --current-box /local/espn_current_player_box_2026.csv \
  --hoopr-box /local/hoopr_player_box_2026.csv \
  --hoopr-box /local/hoopr_player_box_2025.csv \
  --injuries /local/injuries_2027-01-01.csv \
  --evidence /local/reviewed_evidence.csv
# Alternatively/additionally supply --roster-bundle /local/roster_captures.json.
python -m unittest discover -s tests -p 'test_player_registry.py' -v
```

Outputs JSON to stdout with input hashes and source-specific candidate counts.
Run only on authorized local inputs. Keep the report outside production paths.

## January 1 discovery replay

Actual archived January 1 injury file had 126 rows, all with blank team and
player ID. Source data pinned to the base main SHA above. Before any web evidence,
the current ESPN season alone provides 103/126 unique historical team/ID
candidates (78 recent, 25 stale). Adding the two preceding hoopR ESPN seasons
(ending 2025 and 2026) recovers 17 more: **120/126** (78 recent, 42 stale).
83,181 usable historical rows; 33 non-player placeholders and 125 exhibition
rows excluded. The remaining six had no exact prior box identity.

A separate retrospective manual lookup using public roster listing observations,
ESPN-ID mirrors and the official Dec 31 trade announcement supplied 25 reviewed
assertions (21 roster/name-team assertions and four transaction assertions,
not a complete roster snapshot). Result: **126/126 team candidates, 125/126 ESPN
ID candidates, 125/126 both**. Five of the six initially unmatched ESPN IDs
were found in published ESPN-ID mirrors; one remaining Memphis player's team
was corroborated but the ESPN ID was left blank rather than substitute an NBA ID.
76 recent-history, 25 stale-history, 24 reviewed team+ID candidates and one
reviewed team-only. Four Dec 31 trade entries were reconciled to their new teams;
historical data remains unchanged. The replay uses review observation times
later than the morning scrape and is **not** a morning forecast or a valid
prospective pre-tip backfill. All membership verification flags remain false;
101 injury rows still rely solely on historical team inference.

Sources inspected manually (not automated ingestion):
[dated roster directory](https://draftadynasty.com/basketball/players?season=2027),
[official trade announcement](https://www.nba.com/wizards/news/wizards-acquire-moses-moody-future-first-round-pick),
[ESPN ID mirror example](https://playathletex.com/directory/basketball-nba-espn-5105571).
No actual source/player rows or web evidence CSV committed. All 24 fictional
fixture tests passed locally. Full CI not yet verified.

## Integration gate

1. Confirm an authorized roster source and acquire timestamped, complete team
   payloads daily. Compare with transaction evidence; track both current
   membership and availability separately.
2. Run prospective side-by-side identity enrichment without rewriting injuries.
   Review all stale/conflicting/unmatched rows and all cross-team player moves.
3. Feed the separate registry into a shadow injury/rotation replay, pair the
   exact forecast cohort and test minutes/prop accuracy and coverage before
   seeking approval for live integration.

## January 1 continuation: daily shadow refresh

The new `registry_shadow_refresh.py` ties together the injury archive, historical
identity registry, optional roster evidence and the dated forecast slate. It is
deliberately an **offline advisory** command, not a scheduled collector or
production override. It reports invalid/missing original fields, candidate
identities, unresolved rows, duplicate names, fresh roster listing matches,
and candidate counts for each scheduled team.

### Roster source discovery

The [SportsDataverse ESPN NBA roster release](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/espn_nba_rosters)
publishes season-end-year roster assets. Its documented roster fields include
`season`, `team_id`, `athlete_id`, `display_name`, `full_name` and status.
This is the same ESPN ID namespace as our existing box-score registry.
Published release/documentation metadata inspected January 1 was older than the
slate; the actual CSV could not be retrieved and its roster observation time,
coverage and upstream permissions have not been verified. No new paid service
is required by the implementation, but this is not yet an authorized live feed.

An optional `--roster-seed` local CSV and `--seed-metadata` JSON sidecar accept
this documented schema (tested with synthetic fixtures). The sidecar requires
`sha256`, `retrieved_at` (offset-aware), and `source_url` (the matching
SportsDataverse season CSV release URL). Seeds contribute name/ID evidence
**only**, never team membership; retrieval time is not source freshness.
An optional operator-supplied `--roster-bundle` uses the existing capture format
plus explicit `source_as_of` for each team. Only compatible, fresh declared
source time and acquisition time, each within 24 hours of the cutoff, permit
advisory current-team assertions. Missing or stale source time permits only
identity seeds. Future timestamps, contradictory timestamps, malformed
payloads, duplicate team captures, and conflicting fresh cross-team identities
are rejected or isolated. Every franchise is visible in the coverage report.
A structurally complete bundle means a fresh declared, nonempty listing for
each of 30 teams, not proof that every player is listed. Neither identity
matches nor freshness verifies source authenticity, team submission, game
availability, or eligibility to modify predictions.

### Example

```bash
python -m registry_shadow_refresh --slate-date 2027-01-01 \
  --as-of 2027-01-01T14:20:42.052304+00:00 \
  --current-box /local/espn_current_player_box_2026.csv \
  --hoopr-box /local/hoopr_player_box_2026.csv \
  --hoopr-box /local/hoopr_player_box_2025.csv \
  --injury-snapshot /local/injuries_20270101T142008Z.csv.gz \
  --slate-json /local/predictions_2027-01-01.json > /local/registry-shadow.json
# Optionally add --roster-bundle or --roster-seed plus --seed-metadata.
python -m unittest discover -s tests -p 'test_*registry*.py' -v
```

Archive filename seconds are treated conservatively as an exclusive capture
upper bound rounded to the following second; the archive and all row scrape
timestamps must precede the audit cutoff. Forecast generation must also be
at or before the cutoff. SHA-256 hashes preserve input provenance.

### Seven-day historical archive replay

Using the pinned base main data and each forecast's own generation time,
select the latest eligible archived injury snapshot, and only historical box
games strictly before that Eastern slate date. No external roster or later
manual evidence included. Historical boxes are reconstructed from the pinned
repository data, not authenticated point-in-time copies. Counts are rows
(including repeats across days), not unique players or verified current teams.

| Eastern slate | Raw missing team and ID | Both historical candidates | Fresh roster matches | Candidate rows on slate |
|---|---:|---:|---:|---:|
| Dec 26 | 111 | 105 | 0 | 66 |
| Dec 27 | 109 | 104 | 0 | 89 |
| Dec 28 | 116 | 111 | 0 | 26 |
| Dec 29 | 116 | 111 | 0 | 66 |
| Dec 30 | 112 | 106 | 0 | 44 |
| Dec 31 | 119 | 113 | 0 | 32 |
| Jan 1 | 126 | 120 | 0 | 53 |
| Total | 809 | 770 (95.2%) | 0 | 376 |

All seven eligible archives replayed. 39 rows lack one or both candidates.
January 1 still has zero supplied fresh roster captures across 30 franchises
and 6 unresolved identity rows; its 120 historical candidates are distinct
from the earlier retrospective 125/126 result using later manual evidence.
These are recovery/coverage results, not accuracy of current roster membership,
injury status, minutes, or predictions. The priority remains a permitted and
dated roster capture source followed by prospective shadow comparisons. No
production integration, collection schedule, or paid calls are enabled here.
42 focused unit tests (24 original + 18 new) passed locally.
