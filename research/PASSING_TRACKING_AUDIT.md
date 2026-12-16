# True passing opportunities — source-validation pilot (research only)

## Source evidence, December 16, 2026

The [official NBA single-day passing table](https://www.nba.com/stats/players/passing?DateFrom=12%2F15%2F2026&DateTo=12%2F15%2F2026&PerMode=Totals&Season=2026-27&SeasonType=Regular+Season) displayed 42 rows, all GP=1, for the Dec 15 Eastern slate. The direct stats API timed out in the research environment; browser access to the public table succeeded. This does not establish reliable unattended access, data licensing for automated collection, or coverage across the league. No provider subscription or Odds API request was made. Raw NBA rows are intentionally not committed.

Cross-check: manually normalized the displayed player, team, date, GP, minutes, assists, potential assists and passes counts, then tested the validator against `data/raw/result_player_box_2026-12-15.csv` at main commit `9bc98191eb3cd24d909321c13594c71a405c5eb1`. All 42 played appearances across two games matched uniquely on normalized player name + team, with exact agreement on minutes and actual assists. Four had zero potential assists; one had actual assists greater than potential assists. These five have undefined or nonconforming conversion, not zero or clipped conversion. The remaining 37 have numeric conversion; 95 assists / 177 potential assists = 53.7% pooled conversion in this sample only. No predictive accuracy conclusion.

NBA potential assists are tracking-based passes preceding a shot (see [NBA glossary](https://www.nba.com/stats/help/glossary)). They are not the V2 on-court teammate **made** field-goal proxy. Preserve separate feature names and do not substitute one for the other. The pilot flags `actual assists > potential assists` conservatively; this is not proof of a recording error because the tracking definition can differ from the official assist definition.

## Offline validation

Run from the repository root:

```sh
python -m research.passing_tracking_audit --date 2026-12-15 \
  --tracking /path/to/single-day-normalized.csv \
  --box /path/to/result_player_box_2026-12-15.csv
```

Tracking CSV header: `game_date,gp,player_name,team_abbr,minutes,passes_made,passes_received,ast,potential_ast`. Only one Eastern slate, Totals mode and GP=1. The operator must verify the source filters, retrieval date, and whether the box file covers all finals; the validator cannot independently authenticate supplied CSV provenance or detect games absent from both inputs. Preserve source URL/retrieval timestamp with privately saved input outside the repo. There is no automation, new provider dependency, training, or production consumer.

The conservative pilot blocks all output rows on date, duplicate/ambiguous identity, invalid count, incomplete coverage or box mismatch. Minute rounding differences are intentionally blocked for manual resolution. DNPs are excluded; zero denominators and ratios above one produce null conversion while retaining observed counts as research evidence. For historical evaluation, never use the same-game tracking data to forecast that game.

## Next gate

1. Check permission and feasibility of date-specific repeatable acquisition without circumventing access controls; verify several larger and historically separated slates and explicit source availability timestamps. BALLDONTLIE documents game-level passing tracking as a paid GOAT feature, but no purchase/access was verified.
2. Build prior-only rolling potential assists per minute and pooled assist conversion (sum assists / sum qualifying potential assists); investigate source-definition exceptions rather than treating exactly one game ratio as a skill estimate. Shrink small samples. Keep dataset coverage and availability explicit.
3. Register a discovery/holdout split and compare minutes × opportunity rate × conversion against V1, existing V2, and the sportsbook line. Evaluate MAE, calibration, coverage and paired game/date uncertainty. Require independent forward evidence before any promotion.

This is an offline validator, not a collector or a claim of live availability. Unit tests use synthetic rows only. No raw player tracking data or private result file is committed.
