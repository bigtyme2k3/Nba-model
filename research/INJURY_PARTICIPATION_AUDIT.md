# Phase 2 — Injury coverage and player participation audit

**Research only.** Baseline: `0848c95924c1d9f4f0e773ffcc70c99a70bfafd9`. Discovery period: 2026-12-12 through 2026-12-29 inclusive (Eastern slate dates). No new collector/API requests, runtime consumers, forecast changes, qualification changes, data writes, or promotion. This does not replace or duplicate the proposed team injury source recovery in PR #76. It measures whether archived availability signals are suitable inputs for rotation redistribution.

## Reproduce

```sh
python injury_participation_audit.py --start 2026-12-12 --end 2026-12-29
python -m unittest discover -s tests -p test_injury_participation_audit.py -v
```

Use the pinned archives (execution_daily, injury_snapshots, daily injury CSVs, player_logs, result_player_box, raw final_availability). Output is JSON to stdout, not a production artifact. The ten independent fixture tests cover timestamp bounds, staleness, duplicate evidence, prior-only identities, trades, conflicting tips, missing versus explicit DNP, game identity, final window and missing-outcome bounds.

## Design and limits

- Game anchors: exact canonical away/home pair and one unambiguous provider tip from valid archived PRETIP_EXECUTION rows, on the Eastern slate date. Compare to raw final-check tip when present; exclude disagreement rather than shift thresholds. This is a retrospective clock-based replay, not proof that a forecast ran at T-45 or T-15 or that provider tip always equaled actual tip. Games without execution evidence are not represented.
- T-45 and T-15: latest timestamped snapshot available at or before that cutoff, with a two-hour maximum age for both archive and scrape. Compressed archive write timestamps use a conservative next-second bound. Empty or inconsistent-date/timestamp files are rejected; stale/missing/conflicting captures are not clearance. No lookahead to later captures.
- Candidates: unique exact normalized name and numeric prior player ID from latest observed team in preceding 30 days, strictly before that slate. Conflicting recent team or name identities are excluded. This is a recent-history cohort, not an authoritative roster or the priced-prop population; new arrivals and long-term absences may be missing, prior team membership may be stale.
- Explicit status is joined only by exact name, with team and player ID checked if actually supplied. Unscoped name-only matches remain advisory. A listed row does not certify team-wide coverage; an unlisted row cannot mean healthy. Duplicate conflicting designations are unknown. No probabilities are assigned to missing reports.
- Outcomes: exact pair in dated ESPN box, unique prior ID plus name and same team, positive minutes and explicit non-DNP = PLAYED; explicit DNP without positive minutes = DNP_EXPLICIT; missing, ambiguous, zero minutes without DNP, contradiction = UNKNOWN. Never count absence from a box as nonparticipation.
- Final lineup cohort is separate: latest unique raw capture within T-5 to T-20, exact event ID and team pair for final grade, complete five distinct confirmed names and source IDs. NBA and ESPN IDs are different namespaces, so exact same-team/game unique name is used for box validation. Confirmed lineup remains advisory; no transfer of final signal to earlier statuses.
- The report gives rates conditional on observed outcomes and worst/best possible rates over all candidates, rather than treating missing outcomes as DNP. Descriptive repeated player-game observations, not independent trials or a calibrated probability estimate. No retrospective thresholds are selected for deployment.

## Archived results

135 execution games, 135 unique result games; all 135 have qualifying snapshots at each horizon. There were no rejected files or observed final/provider tip disagreements in this replay. 4,171 prior-history candidate player-games in each horizon. Captures are league-wide and populated, but every explicit matched status in this sample has **name-only advisory** scope.

| T-15 report status | Total | Played | Explicit DNP | Unknown | Played-rate bounds |
|---|---:|---:|---:|---:|---:|
| OUT | 489 | 14 | 43 | 432 | 2.86–91.21% |
| QUESTIONABLE | 141 | 71 | 16 | 54 | 50.35–88.65% |
| UNLISTED_UNVERIFIED | 3,541 | 2,818 | 402 | 321 | 79.58–88.65% |

T-45: OUT 486 (15 played, 42 explicit DNP, 429 unknown); QUESTIONABLE 156 (81 played, 18 explicit DNP, 57 unknown); unlisted 3,529 (2,807 played, 401 explicit DNP, 321 unknown). From T-45 to T-15, four QUESTIONABLE became OUT; 11 QUESTIONABLE and one OUT became unlisted, not proof of recovery. There were 141 stable QUESTIONABLE and 485 stable OUT rows. A total of 14 T-15 OUT matches played; advisory-name association, outdated status, unmeasured changes and other source problems are potential explanations, not established causes. Unknown OUT outcomes (432/489) preclude reliable status-based participation probability estimation. Known-only 14/57 played is subject to severe missing-label selection.

### Independent final availability

| Evidence | Result |
|---|---:|
| Games with eligible archived final capture | 96/135 (71.1%) |
| Final team captures in T-10 to T-15 | 186/192 |
| Team injury coverage marked REPORTED | 0/192 |
| Teams with full confirmed five | 190/192 |
| Confirmed starters with positive minutes | 948/950 (99.79%) |
| Of those, marked starter in box | 948/948 |
| Explicit DNP despite confirmed lineup | 2/950 |

The 96 eligible final captures all overlap the execution-game cohort in this period. Two archival contradictions: Payton Pritchard (Boston, Dec 16; ESPN event 401910117) and Jalen Duren (Detroit, Dec 18; 401910138), both captures approximately 13 minutes before scheduled tip. An archive contradiction is not a verified explanation or proof of a last-minute scratch. The very high confirmed-starter participation rate is **not** a global participation model or injury-feed cure.

## Decision and next step

1. Keep live availability and minutes logic unchanged. Confirmed lineup is strong positive evidence deserving additional shadow monitoring; not guaranteed minutes and not clearance of an explicit OUT/conflict.
2. Review PR #76 and validate its team-source recovery on real, independently timestamped captures after owner approval. Track game/team coverage and unknown versus verified statuses separately from successful HTTP fetches.
3. Obtain a reliable explicit roster/inactive outcome population (existing authorized game boxes and team-scoped injury sources first, no new subscription). Preserve missing as unknown; compare matched roster coverage, ID conflicts, late changes, start/participation actuals and out-list contradictions. Verify genuine nonparticipants rather than filling missing box rows with zero.
4. Freeze a prospective audit on 2026-12-30 onward, compare T-45/T-15 and final check, measure participation calibration only if outcome coverage is adequate. Predeclare sample/coverage and proper-score criteria before fitting any participation probability; report by status and game/date clusters. Then evaluate minutes conditional on playing and expected minutes jointly versus unchanged M2/M5c in shadow. No live authority or automatic promotion.

Phase 1 rotation-intelligence and this research can be evaluated independently. Neither should be promoted because of an attractive discovery statistic.
