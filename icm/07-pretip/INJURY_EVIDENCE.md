# Final injury evidence recovery — advisory only

## Observed problem (December 26, 2026)

Pinned main revision: `e3a647f5e44fab48eed938dcda896c1838970166`.

The five December 25 final checks were captured approximately 13 minutes before the scheduled tip; all ten starting fives were confirmed, but the ESPN injury source returned "No recognizable injury groups". The regular injury collector already accepts flat or unscoped injury items. The saved dated CSVs contain 112 December 25 and 110 December 26 rows, all with empty team and player ID fields. They do not establish the original raw JSON shape or true team coverage. The final checker previously discarded every group without an explicit team ID.

## Proposed evidence hierarchy

- Preserve explicit ESPN league team groups with valid, distinct named statuses. Duplicate groups, malformed items, duplicate names and unknown statuses fail closed.
- Only for teams missing an explicit group in the currently eligible games, try the existing ESPN team-specific endpoint (maximum four concurrent requests, 12-second per-request timeout). Require **matching explicit team identity**, nonempty rows and valid distinct statuses before using the fallback as REPORTED. A 404, empty response, missing/conflicting identity or malformed result is **not** a clear report.
- Retain recognizable named rows from unscoped nested groups and flat shapes; exact normalized name and unique official NBA slate roster identity may associate a row for **advisory review only**. The NBA game pair must uniquely match a currently eligible game. Duplicate names/IDs and unknown statuses remain unresolved. NBA and ESPN IDs are separate namespaces.
- Name-only matches do not certify completeness, do not independently clear an earlier OUT, and cannot authorize any model, minutes, gate or wager change. A new or conflicting name-only row downgrades coverage rather than silently overriding an explicit group.
- Persist counts of eligible teams, explicit reports, fallback teams checked, unassigned rows, advisory roster matches and unresolved rows. Keep the unresolved named observations in the capture artifact. The published team entries include source attribution and label name-only matches as unverified. The original post-fetch schedule and time-window verification remains a hard requirement.

## Offline validation

The archived immutable injury CSV snapshots were matched to each of the five Christmas Day published final-availability snapshots using only the latest snapshot with its conservative filename upper bound and every row timestamp before the original audit. In a synthetic reconstruction of unscoped league rows, with the captured confirmed starters as the only available official roster identities (not the full live roster feed), three advisory name matches appeared: one in Philadelphia–Los Angeles and two in Denver–Golden State. There were **zero** verified team reports; the prior CSVs are not contemporaneous raw final-check responses and the team endpoints were deliberately mocked unavailable. This is a limited replay of potential positive evidence, not a historical correction or proof that the live upstream team schema works.

Focused baseline and new final-availability/consumer tests: 20 passing. Cases include flat and unscoped groups, malformed and conflicting rows, missing identities, fallback partial/empty, wrong matchup, duplicated names and IDs, confirmation/OUT conflicts, captured evidence summary, and unchanged pre-tip recheck. No live source requests, scheduled workflow edits, paid API calls, predictions, historical snapshots, or qualification changes.

## Deployment acceptance

Review this draft before merging. On a future actual capture, inspect coverage by team, fallback response identity, name-match/unresolved counts, source errors, and actual receipt time. Missing or empty data must stay unverified. The separate final-availability shadow consumer still requires VERIFIED/REPORTED team coverage and an adequately fresh baseline; there is no live authority. If the ESPN feed continues to omit team identities and team endpoints are empty, use positive observed name matches only and investigate a fresh authoritative team-identified source before improving coverage claims.
