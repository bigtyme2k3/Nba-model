# True passing opportunities — source-validation pilot (research only)

> **SOURCE BLOCKED — Dec 16, 2026.** NBA.com's [Terms of Use, section 9](https://www.nba.com/termsofuse) restrict gambling-related use of NBA site statistics. The earlier small exploratory comparisons below are retained only as historical audit history, not authorized model evidence; do not reuse their inputs, expand collection or import that source into this project. The owner chose existing data only, with no new subscription. No provider has been cleared. True tracking research is paused. The separate [primary assist-leader absence proxy](PRIMARY_HANDLER_ABSENCE_SHADOW.md) uses the existing final box and forecast history only.
>
> Both tracking CLI entry points now require a reviewed source manifest for the exact input file; public NBA domains fail closed. This is a manual provenance gate, not a legal determination. The manifest must contain provider, HTTPS source_url, rights_evidence, rights_review_status=VERIFIED_FOR_INTENDED_USE, owner_approval_reference, retrieved_at_utc (timezone-aware) and input_sha256. The owner must obtain and verify actual permission for the intended use before approving any real input. No manifest for the NBA site or a paid service is approved. Synthetic unit tests remain permitted.


## Source evidence, December 16, 2026

The [official NBA single-day passing table](https://www.nba.com/stats/players/passing?DateFrom=12%2F15%2F2026&DateTo=12%2F15%2F2026&PerMode=Totals&Season=2026-27&SeasonType=Regular+Season) displayed 42 rows, all GP=1, for the Dec 15 Eastern slate. The direct stats API timed out in the research environment; browser access to the public table succeeded. This does not establish reliable unattended access, data licensing for automated collection, or coverage across the league. No provider subscription or Odds API request was made. Raw NBA rows are intentionally not committed.

Cross-check: manually normalized the displayed player, team, date, GP, minutes, assists, potential assists and passes counts, then tested the validator against `data/raw/result_player_box_2026-12-15.csv` at main commit `9bc98191eb3cd24d909321c13594c71a405c5eb1`. All 42 played appearances across two games matched uniquely on normalized player name + team, with exact agreement on minutes and actual assists. Four had zero potential assists; one had actual assists greater than potential assists. These five have undefined or nonconforming conversion, not zero or clipped conversion. The remaining 37 have numeric conversion; 95 assists / 177 potential assists = 53.7% pooled conversion in this sample only. No predictive accuracy conclusion.

NBA potential assists are tracking-based passes preceding a shot (see [NBA glossary](https://www.nba.com/stats/help/glossary)). They are not the V2 on-court teammate **made** field-goal proxy. Preserve separate feature names and do not substitute one for the other. The pilot flags `actual assists > potential assists` conservatively; this is not proof of a recording error because the tracking definition can differ from the official assist definition.

## Offline validation

Run from the repository root:

```sh
python -m research.passing_tracking_audit --date 2026-12-15 \
  --tracking /path/to/authorized-single-day-normalized.csv \
  --source-manifest /private/verified-source-manifest.json \
  --box /path/to/result_player_box_2026-12-15.csv
```

Tracking CSV header: `game_date,gp,player_name,team_abbr,minutes,passes_made,passes_received,ast,potential_ast`. Only one Eastern slate, Totals mode and GP=1. The operator must verify the source filters, retrieval date, and whether the box file covers all finals; the validator cannot independently authenticate supplied CSV provenance or detect games absent from both inputs. Preserve source URL/retrieval timestamp with privately saved input outside the repo. There is no automation, new provider dependency, training, or production consumer.

The conservative pilot blocks all output rows on date, duplicate/ambiguous identity, invalid count, incomplete coverage or box mismatch. Minute rounding differences are intentionally blocked for manual resolution. DNPs are excluded; zero denominators and ratios above one produce null conversion while retaining observed counts as research evidence. For historical evaluation, never use the same-game tracking data to forecast that game.

## Next gate

1. Check permission and feasibility of date-specific repeatable acquisition without circumventing access controls; verify several larger and historically separated slates and explicit source availability timestamps. BALLDONTLIE documents game-level passing tracking as a paid GOAT feature, but no purchase/access was verified.
2. Build prior-only rolling potential assists per minute and pooled assist conversion (sum assists / sum qualifying potential assists); investigate source-definition exceptions rather than treating exactly one game ratio as a skill estimate. Shrink small samples. Keep dataset coverage and availability explicit.
3. Register a discovery/holdout split and compare minutes × opportunity rate × conversion against V1, existing V2, and the sportsbook line. Evaluate MAE, calibration, coverage and paired game/date uncertainty. Require independent forward evidence before any promotion.

This is an offline validator, not a collector or a claim of live availability. Unit tests use synthetic rows only. No raw player tracking data or private result file is committed.

## Expanded source check (Dec 16, 2026)

Three additional official NBA date-filtered Totals pages were inspected with all displayed rows selected: [Dec 12](https://www.nba.com/stats/players/passing?DateFrom=12%2F12%2F2026&DateTo=12%2F12%2F2026&PerMode=Totals&Season=2026-27&SeasonType=Regular+Season), [Dec 13](https://www.nba.com/stats/players/passing?DateFrom=12%2F13%2F2026&DateTo=12%2F13%2F2026&PerMode=Totals&Season=2026-27&SeasonType=Regular+Season), [Dec 14](https://www.nba.com/stats/players/passing?DateFrom=12%2F14%2F2026&DateTo=12%2F14%2F2026&PerMode=Totals&Season=2026-27&SeasonType=Regular+Season). Compared each team's sorted normalized player-name/minutes/actual-assist tuple fingerprint (64-bit FNV-1a over newline-separated ASCII tuples) and row count with the corresponding final box at main commit `9bc98191eb3cd24d909321c13594c71a405c5eb1`. This is a compact cross-source consistency check, not a replay of every row through the CSV validator, and has a theoretical checksum collision risk. All displayed rows had GP=1 and no duplicate normalized name/team keys.

| Slate | Games | Played appearances matching fingerprints | Usable single-game conversion | Zero denominator, AST=0 | AST > potential |
|---|---:|---:|---:|---:|---:|
| Dec 12 | 8 | 177/177 | 148 | 18 | 11 |
| Dec 13 | 6 | 129/129 | 104 | 18 | 7 |
| Dec 14 | 11 | 244/244 | 198 | 30 | 16 |
| Dec 15 (earlier row-level replay) | 2 | 42/42 | 37 | 4 | 1 |
| Total | 27 | 592/592 | 487 | 70 | 35 |

Two Miami team fingerprints initially differed. Both resolved to the explicit spelling alias NBA `Bobby Portis Jr.` versus ESPN `Bobby Portis`. Minutes and official assists agreed on both dates after reconciliation. The validator now normalizes that one documented alias; unrelated suffixes are not stripped and duplicate identities still fail closed. Raw tracking tables are not committed.

Coverage is **not** guaranteed: the [Dec 11 Regular Season tracking page](https://www.nba.com/stats/players/passing?DateFrom=12%2F11%2F2026&DateTo=12%2F11%2F2026&PerMode=Totals&Season=2026-27&SeasonType=Regular+Season) displayed no data although ESPN contains final game `401909456`. Five San Antonio player totals for the Dec 1–13 range are consistent with that omitted game. This is an observed gap under the selected filter, not proof of the reason or that every alternate provider/filter lacks data.

## Aggregate opportunity conversion discovery replay

A separate read-only script, `research/passing_conversion_shadow.py`, evaluates one historical date with 13 calendar days of manually sourced NBA Totals ending two days before target slate. Inputs must verify displayed date range, Totals, season and retrieval time externally. It compares the named players' GP and actual assists exactly against the complete corresponding final-box files, requires a unique same-team ESPN identity, allows a rounding bound of (GP+1)/2 minutes for displayed whole-minute totals, and requires >=5 games, >=100 minutes. All inputs absent/ambiguous/mismatched fail closed. Forecasts are original unique same-slate pretip AST records from the frozen ledger; target actuals come exclusively from final boxes. The aggregate approach cannot identify all invalid single-game conversion rows hidden inside totals, so this is a **discovery-only** method, not equivalently validated daily history or a prospective model.

Fixed before reading the range totals: prior potential assists per minute times the archived projected minutes times (prior assists + 10)/(prior potential assists + 20), i.e. shrink aggregate conversion toward 50% with 20 pseudo-opportunities. The unshrunken aggregate opportunity factorization cancels algebraically to raw assists/minute; compare against that raw-rate baseline as well as V1, V2 and market line. The pseudo-count is an exploratory assumption, not a fit to the replay. No same-game tracking data enters the formula.

Example offline command, with a manually prepared CSV header `history_start,history_end,player_name,team_abbr,gp,minutes,ast,potential_ast`:

```sh
python -m research.passing_conversion_shadow --date 2026-12-15 \
  --tracking /private/authorized-range-totals.csv \
  --source-manifest /private/verified-source-manifest.json --box-dir data/raw \
  --ledger data/history/nba_forward_predictions.jsonl
```

### Dec 15 retrospective discovery (not independent confirmation)

NBA [Dec 1–13 aggregate source](https://www.nba.com/stats/players/passing?DateFrom=12%2F01%2F2026&DateTo=12%2F13%2F2026&PerMode=Totals&Season=2026-27&SeasonType=Regular+Season) accessed Dec 16 and manually normalized only the 20 named forecast rows. Tested on frozen ledger rows in the previously downloaded repository snapshot and current final box CSVs at `9bc98191eb3cd24d909321c13594c71a405c5eb1`. Eight of 20 forecasts across two games passed (40% coverage); seven insufficient history, five prior coverage mismatch. Two of the eight have a one-minute rounding difference. No new odds were fetched and no bets or CLV are inferred.

| Arm | Mean absolute error (assists) | Signed mean error |
|---|---:|---:|
| V1 | 0.9813 | +0.0863 |
| Existing V2 | **0.8388** | +0.1113 |
| Market line | 1.1250 | +0.1250 |
| Prior raw AST/min x projected minutes | 1.0908 | -0.0325 |
| Opportunity rate x shrunk conversion x projected minutes | 0.9971 | -0.0745 |

The candidate improved the simple prior rate by 8.6% but did not beat V1 or V2. Eight correlated predictions from two games is much too little for evidence, and retrospective totals retrieved after tip have no proven historical availability/revision timestamp. Do not promote. The single-date validator remains more conservative than this aggregate experiment. Continue with authorized repeatable per-game data acquisition, missing-slate coverage logging, actual availability timestamps, a frozen minimum sample (>=100 eligible props across >=20 distinct slates, report coverage and paired per-slate uncertainty), independent prospective holdout, and matched comparator MAE / calibration. The adoption gate requires improved V2 performance and predeclared independent confirmation; no changes to production or scheduling.
