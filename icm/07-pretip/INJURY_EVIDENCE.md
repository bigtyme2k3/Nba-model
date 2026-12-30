# Final injury evidence recovery — advisory only

## Observed problem (December 26, 2026)

Pinned main revision: `e3a647f5e44fab48eed938dcda896c1838970166`.

The five December 25 final checks were captured approximately 13 minutes before the scheduled tip; all ten starting fives were confirmed, but the ESPN injury source returned "No recognizable injury groups". The regular injury collector already accepts flat or unscoped injury items. The saved dated CSVs contain 112 December 25 and 110 December 26 rows, all with empty team and player ID fields. They do not establish the original raw JSON shape or true team coverage. The final checker previously discarded every group without an explicit team ID.

## Proposed evidence hierarchy

- Preserve positive explicit ESPN league team groups with valid, distinct named statuses. Empty groups are unknown; duplicate groups, malformed items, duplicate names or player IDs, incompatible explicit row team IDs and unknown statuses fail closed.
- Only for teams missing an explicit group or with an explicitly empty group in the currently eligible games, try the existing ESPN team-specific endpoint (maximum four concurrent requests, 12-second per-request timeout). Require **matching explicit team identity**, nonempty rows and valid distinct statuses before using the fallback as REPORTED. A 404, empty response, missing/conflicting identity or malformed result is **not** a clear report.
- Retain recognizable named rows from unscoped nested groups and flat shapes; exact normalized name and unique official NBA slate roster identity may associate a row for **advisory review only**. The NBA game pair must uniquely match a currently eligible game. Duplicate names/IDs and unknown statuses remain unresolved. NBA and ESPN IDs are separate namespaces.
- Name-only matches do not certify completeness, do not independently clear an earlier OUT, and cannot authorize any model, minutes, gate or wager change. A new or conflicting name-only row downgrades coverage rather than silently overriding an explicit group. Duplicate/unknown unscoped observations that conflict with an existing report downgrade it even if unresolved; explicit conflicting source team identity is not attached to a guessed roster. A malformed or contradictory league group is never silently replaced by fallback. AVAILABLE from any unverified group cannot clear a baseline OUT.
- Persist counts of eligible teams, explicit reports, fallback teams checked, unassigned rows, advisory roster matches and unresolved rows. Version 2 adds per-team league result, fallback outcome (including HTTP status when available), named-row count, receipt time and final scope/quality, plus initial/final scoreboard and league/lineup attempt completion timestamps. These are transport receipts, not source publication timestamps. The capture refuses nonmonotonic receipts and preserves the existing post-fetch window check. Keep the unresolved named observations in the capture artifact. The published team entries include source attribution and label name-only matches as unverified. The original post-fetch schedule and time-window verification remains a hard requirement.

## Offline validation

The archived immutable injury CSV snapshots were matched to each of the five Christmas Day published final-availability snapshots using only the latest snapshot with its conservative filename upper bound and every row timestamp before the original audit. In a synthetic reconstruction of unscoped league rows, with the captured confirmed starters as the only available official roster identities (not the full live roster feed), three advisory name matches appeared: one in Philadelphia–Los Angeles and two in Denver–Golden State. There were **zero** verified team reports; the prior CSVs are not contemporaneous raw final-check responses and the team endpoints were deliberately mocked unavailable. This is a limited replay of potential positive evidence, not a historical correction or proof that the live upstream team schema works.

Focused baseline and new final-availability/consumer tests: 20 passing. Cases include flat and unscoped groups, malformed and conflicting rows, missing identities, fallback partial/empty, wrong matchup, duplicated names and IDs, confirmation/OUT conflicts, captured evidence summary, and unchanged pre-tip recheck. No live source requests, scheduled workflow edits, paid API calls, predictions, historical snapshots, or qualification changes.

## Deployment acceptance

Review this draft before merging. On a future actual capture, inspect coverage by team, fallback response identity, name-match/unresolved counts, source errors, and actual receipt time. Missing or empty data must stay unverified. The separate final-availability shadow consumer still requires VERIFIED/REPORTED team coverage and an adequately fresh baseline; there is no live authority. If the ESPN feed continues to omit team identities and team endpoints are empty, use positive observed name matches only and investigate a fresh authoritative team-identified source before improving coverage claims.

## Phase 3 reliability hardening and archived baseline (December 30, 2026)

The prior draft could treat an explicitly empty league group as REPORTED, silently accept duplicate ESPN athlete IDs or an explicitly conflicting row team identity, skip conflicting duplicate unscoped names without downgrading a named report, or let an AVAILABLE row from a malformed group clear a prior OUT. These cases now fail closed. Positive fallback is permitted for missing/empty groups only when the response has the exact explicit requested team identity and distinct, valid, nonempty injury rows; mixed flat/grouped response shapes are rejected. A fallback with malformed or conflicting rows remains unverified. REPORTED means a positive scoped source observation, not a guarantee of whole-roster completeness or clearance of unlisted players.

The existing schedule/pregame recheck, advisory-only policy, shadow consumer and published forecasts are unchanged. The capture-level summary describes the initial eligible teams attempted; the offline coverage checker counts only completed eligible final game/team observations. No new scheduled workflows or paid collectors.

### Read-only coverage monitor

```sh
python injury_source_coverage.py --root . --start 2026-12-12 --end 2026-12-29
python -m unittest discover -s tests -p 'test_final_availability*.py' -v
python -m unittest discover -s tests -p test_injury_source_coverage.py -v
```

The monitor uses exact pre-tip execution schedule evidence as a coverage denominator (not the entire NBA schedule), Eastern dates, unique event/pair/tip, exact 5–20 minute window, latest unambiguous captures, and distinct team-game observations. It separates archived REPORTED labels from V2 positive scoped evidence with consistent team diagnostics and monotonic receipts. It counts fallback response categories from the latest selected capture only, not all HTTP requests. The report goes to stdout and has no authority over the model.

Baseline archive pinned at `0848c95924c1d9f4f0e773ffcc70c99a70bfafd9`, December 12–29:

| Metric | Observed |
|---|---:|
| Pre-tip execution games | 135 |
| Valid final captures with exact execution match | 96/135 (71.11%) |
| Final team-game observations, covering all 30 teams | 192 |
| T-10 to T-15 observations | 186/192 (96.88%) |
| Injury coverage recorded REPORTED | 0/192 |
| Unverified injury coverage | 192/192 |
| Legacy team observations lacking V2 receipt diagnostics | 192/192 |
| Rejected/ambiguous capture rows | 0 |

The legacy archive cannot provide actual team endpoint response bodies, receipt evidence or positive fallback validation. Do not reinterpret the 192 legacy observations as failed fallback requests; the proposed fallback was not deployed. Phase 2 participation findings are also advisory discovery evidence (PR #80), not a calibration sample or evidence of full roster coverage. No real live requests were made as part of this work.

Validation: 33 focused final-availability tests and 6 coverage-report tests passed locally. Fixtures cover empty/positive fallback, transport errors, ambiguous response shape, duplicate IDs, cross-team conflicts, unresolved duplicate names, malformed AVAILABLE vs baseline OUT, source timing, legacy diagnostics, and exact schedule matching. The per-team capture monitor has no model consumers.

### Prospective review (after explicit owner merge approval)

Use the existing final-availability capture path only after the review/merge decision; do not dispatch duplicate requests merely to collect evidence. Measure on the next seven completed slates (a proposed research review window, not a promotion gate):
- fraction of execution games with final captures; fraction within target T-10 to T-15 window;
- positive scoped team reports / captured team-game observations, by league vs fallback source, and by team; unresolved/invalid and legacy counts;
- typed fallback outcome and receipt ordering; compare positive team reports to the actual archive rows;
- check late availability changes, confirmed starters and observed box results separately, with explicit DNP distinguished from missing boxes.

Review any identity/timestamp contradiction, unresolved status or coverage shortfall before using positive report evidence downstream. Do not fit participation probabilities from this sample until an adequate explicit roster/outcome population is available. The existing phase 2 audit can be rerun on new captures without backfilling old evidence. No automatic promotion, threshold change, or model-authority change is proposed.
