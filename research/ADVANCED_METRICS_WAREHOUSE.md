# Advanced basketball metrics warehouse — V1 (2026-12-23)

## Scope and existing inventory

Descriptive analysis only. No predictions, fitted models, thresholds, paid API requests, network collectors, training, workflow changes, or live publication. Source of truth remains the original model/evidence files. A new, isolated SQLite file is built only when explicitly invoked, never over an existing output. Standard-library Python 3.11+; no new software dependency.

Audit of main at `edda43e1c26d19c7017107d7ea2c54a2e78711b2`:
- `collect_stats.py` already archives hoopR historical boxes and ESPN current boxes/schedules. Current player source lacks personal fouls; historical source includes them.
- `build_team_features.py` already calculates estimated possessions, ORtg, DRtg, net rating, TS, prior rolling form; `team_box_matchups.py` already builds pooled, prior ten-game eFG, turnovers per estimated possession, ORB%, FTA rate, FT%, three-point attempt and conversion rates and opponent equivalents. For clarity the warehouse's DRtg uses the opponent's estimated possessions, while existing production build uses own possessions; no production semantics are changed. The warehouse separates turnover play rate from turnovers per estimated possession, and FTA/FGA from FTM/FGA. Three-point warehouse rates are observed, not the existing shrunk prior feature.
- `build_player_features.py` already calculates estimated usage, TS, rolling minutes/production and rotation volatility. The warehouse uses team-box counts with estimated on-floor exposure, not the production's summed player-event denominator. No change to existing use of those fields.
- `consistency.py` already reports hit rates, mean/sample SD/median/CV, recent averages and streaks. Warehouse adds IQR, adjusted sample skewness and lag-1 correlation; it does not replace that tab or its grading rules.
- `v2/warehouse.py` has a separate DuckDB play-by-play workflow that may fetch releases. This script does not invoke it, download tracking stats, or assert that true on/off data is available. Existing WOWY research remains separate.

## Source and identity contracts

Four CSVs per source family: schedule, final game summaries, team boxes, player boxes. 2022–2026 hoopR ending-year labels map to season start years 2021–2025. ESPN current 2026 is 2026–27. Explicit source-manifest phases 2=regular, 3=postseason, 5=play-in (observed six play-in games per archived historical season); this is descriptive classification, not a change to production's existing phase policy. Other phases, non-final games, invalid/ambiguous identities, and dates >= exclusive cutoff are excluded. Require exactly two distinct home/away team rows, final game-summary score and team identity agreement, valid integer shots and scoring identity, and historical schedule score and team ID agreement.

Player rows are linked using game ID, team abbreviation/side, normalized team name, stable player ID and date; duplicates/invalid core shooting details are excluded with counts. DNP, zero-minute and unknown appearance rows are preserved separately; omitted from played-game production. Missing or invalid numeric values are NULL, not zero. Missing PF prevents Game Score, not other metrics. Player isolated performance can survive incomplete roster context, but usage/assist/rebound opportunity estimates require reconciled team shooting counts and minutes. Current game duration is inferred only from both valid rosters agreeing within six aggregate player-minutes of a legal NBA duration; otherwise pace and on-floor rates stay unavailable. Historical schedule period is used when valid; otherwise the same inference rule.

The archived game summaries and boxes are related sources, not statistically independent data feeds. The initial current-season check against `scores.csv` found zero score mismatches among 386 matched finals; 52 archived current games lacked a unique final score in that separate file. This supplementary check is not a database eligibility dependency. All input file Git blob hashes and SHA-256 digests are recorded.

### Injury-report absences

Box scores usually omit players who were injured, so a teammate comparison could not tell "out" from "unknown". When the dated daily reports `data/raw/injuries_YYYY-MM-DD.csv` exist (current season only), the build adds an `injury_out` appearance only if every check passes: the row is Out (`status` Out, `severity` OUT, `is_out` true); it was scraped within one day of its `game_date`; the date is before the cutoff; the name normalizes to exactly one player ID among that season's box-score appearances; the player's nearest appearances before and after the date are for the same team (trade windows are skipped; one side is enough when the other does not exist); that team has exactly one accepted game that day; and the box score has no record of the player in that game. A box-score record always wins: players listed Out who actually played stay `played` and are counted. Reports carry no team or player ID, so these rows are a labelled reconstruction, never a DNP, and they do not alter played-game metrics, profiles or consistency. Every outcome is counted in `exclusions` under source `injury_reports`; `--no-injuries` disables the step. The Dec 23 build added 1,510 absences for 237 players (2026–27 regular season), with 25 Out-but-played conflicts, 38 trade-window skips, 1,312 unmatched names (mostly players without a box-score appearance this season) and 1,599 reports on dates the team did not play.

## Formula and output contracts

`metric_catalog` provides the formula, units, and whether each of the 120 metric definitions is estimated. Percent values are on the 0–100 scale (not fractions); eFG% can exceed 100 for some small samples. No ratio is imputed when denominator exposure is zero. Profiles pool numerator and denominator counts, not per-game percentages. Zero-denominator games with known counts still contribute to a pooled ratio (e.g. assists with zero turnovers). Report observed games and total denominator exposure. For net rating the two ratios are pooled independently from matched rows and subtracted; reported exposure is the own-possession denominator. Team vs opponent ratings, turn rates, Four Factors, shot mix and production are deterministic. Box-estimated usage, assists and rebound opportunities assume team event exposure proportional to minutes; impossible on-floor exposure estimates are suppressed rather than capped. These estimates are not tracking or exact on-court stats.

Sources for established conventions:
- NBA Stats glossary: https://www.nba.com/stats/help/glossary
- Four Factors: https://www.basketball-reference.com/about/factors.html
- Definitions (including Hollinger Game Score and box rebound estimates): https://www.basketball-reference.com/about/glossary.html
- Possession approximation: Kubatko et al., *A Starting Point for Analyzing Basketball Statistics* (2007).

No true possession-level lineup, potential assists, touches, drives, defender distance, shot location or expected shot quality data is fabricated. Game Score is a descriptive formula, not a new predictive model. Separate source permission and availability review is required for tracking and play-by-play imports.

### SQLite tables
| Table | Meaning |
|---|---|
| `team_game` | Actual final team-game counts, paired opponent counts and 56 descriptive metrics |
| `player_game` | Actual played player-game counts and 64 descriptive metrics |
| `player_appearance` | Source roster appearances, DNP, zero minutes and unknown; `injury_out` rows from injury reports |
| `injury_absence` | Evidence for each `injury_out` row: report name, status, type, scrape time and file |
| `metric_catalog` | Definitions, units, formula and estimation flag by scope |
| `profile_index` | As-of date, season, phase, team/player ID, last date, games/minutes |
| `profile_metric` | Season-to-date, last 5 and last 10 pooled metrics with observed games/exposure |
| `player_consistency` | Eleven observed categories with mean, sample SD, CV (fraction), median, quartiles/IQR, adjusted sample skewness and lag-1 correlation; undefined values NULL |
| `source_file` | Source filename, SHA-256, Git blob SHA-1, bytes |
| `exclusions` | Explicit source exclusions and unknown counts |
| `metadata` | Version, exclusive as-of date, source commit, research boundary |

Profiles group by season, phase and stable team ID (players also by stable player ID); traded players have separate team-season profiles rather than conflated histories. Last 5/10 refer to observed qualifying played games for players or accepted games for teams. If a group has ambiguous same-day chronology, actual observations remain but profiles are not emitted. Consistency lag skips missing adjacent pairs, not gaps. These are retrospective date-filtered snapshots of a pinned archive, not proven first-observed point-in-time data. Do not join actual game columns as prediction features. Future pregame feature adoption would require separately authorized validation of timestamps and semantics.

### Reproduction
From repository root, without network requests:
```sh
python research/advanced_metrics_warehouse.py --raw data/raw --db /tmp/nba-metrics-2026-12-23.sqlite --as-of 2026-12-23 --source-commit edda43e1c26d19c7017107d7ea2c54a2e78711b2 > /tmp/metrics-report.json
python -m unittest discover -s tests -p test_advanced_metrics_warehouse.py -v
```
Use fresh output paths; script refuses to overwrite and refuses raw or common production destinations. To build only the current season, pass `--hoopr-years` with no values. For past seasons only, pass `--no-current`.

Example query for the current season:
```sql
SELECT i.team, i.player, i.games, i.minutes, m.value, m.observed_games
FROM profile_index i JOIN profile_metric m
USING (as_of, scope, season, phase, team_id, player_id, window)
WHERE i.scope='player' AND i.season=2026 AND i.phase='regular'
  AND i.window='season' AND m.metric='ast_pm'
  AND i.games>=10 AND i.minutes>=100
ORDER BY m.value DESC;
```

## Initial validated backfill

Pinned source: 24 data inputs all matched Git blob hashes at the stated commit. 7,052 of 7,053 eligible archived finals passed team checks; one 2024–25 game failed scoring/identity validation. 14,104 team-game rows, 150,177 played player-game rows, 184,493 appearance observations (33,471 DNP, 642 zero minutes, 203 unknown), 17,199 profile indexes, 1,093,344 profile metric records (may include NULL values), 179,025 consistency records. Coverage is 2021–22 through Dec 22, 2026; the current season contains 438 accepted games and 9,600 player-games. Current team rating and eFG coverage 876/876; pace 870/876; player PTS/min 9600/9600; TS 9153/9600 (zero attempts are undefined); estimated usage 9538/9600; estimated AST% 9511/9600; no current Game Score due lack of player fouls. No force-filled values. Eight focused tests and eight full-database integrity checks passed; SQLite integrity check returned OK. Historical archive contains some source-labeled extra regular games (e.g. cup or other provider classification); records retain that source classification. No automatic model or dashboard integration. No new predictive claims.
