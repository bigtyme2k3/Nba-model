# Market Availability Monitor V1 — shadow discovery protocol

**Status:** Draft/offline research only, proposed 2026-12-27. Not an injury data source, forecast, betting signal, model feature or replacement for the final injury audit. No production, qualification, publication, scheduling, archive or API-quota changes. Do not merge without owner review. Base: `e211b064315db1511d8999a9fcb8d6cc5e4bd97a`.

## Hypothesis

Coordinated movement of player-market lines across independent sportsbook feeds and a player's disappearance from otherwise intact observed markets may be useful prompts for manual availability investigation. Market movements can instead reflect ordinary repricing, role/rotation expectations, provider coverage, book-specific suspension, or other causes. Missing is unknown. No status (OUT, AVAILABLE, minutes restriction, etc.) is inferred. A line-movement count is not a measure of injury-detection accuracy.

## Inputs and first-stage boundary

Use immutable Git revisions of ordinary daily/pre-tip `data/raw/sportsbook_props_DATE.csv`, and `data/raw/closing_captures/DATE/RUN.csv` with the corresponding `data/tracking/closing_receipts/DATE/RUN.json`. Either a daily or pre-tip snapshot can be the earlier observation; the latter must be a verified close under `ESPN_AND_ODDS_EARLIEST_TIP_V1`. The raw dated pre-tip filename is overwritten by subsequent refreshes: pin its actual commit, never substitute the latest file for the earlier observation. If supplied, the contemporaneous pre-tip forecast is identity context only; it cannot be generated after the comparison time or before the earlier quote snapshot. No raw-to-raw pre-tip comparison until a separate reliable cutoff/receipt contract is available. No unverified legacy closes.

Exact same provider event ID, date, provider tip, team pair and independent schedule event identity are required. Reject missing/ambiguous receipts, incomplete row totals, same or reversed capture times, mismatched tips, wrong-slate or post-tip evidence. Both closing receipt and recheck must be 8–25 minutes before the earlier of schedule and provider tips, with at most 30 minutes discrepancy. Both observations must be from pre-tip evidence and the earlier capture must be on the Eastern slate date. Compare only fresh (age 0–30 minutes) valid two-sided single-line markets for the same exact player string, stat and book; duplicate/alternate/unpaired markets are excluded. Do not pool lines across books or convert one book's quote to another. A completely missing event is NOT_COMPARABLE rather than an absence. The three core books are FanDuel, DraftKings and Fanatics. Novig is excluded from line comparisons, but any later observed player row can suppress a missing-player candidate.

## Frozen discovery rules (not optimized)

- **Cross-book line movement:** two or more exact same-book pairs moving in the same direction, no opposing observed movement. Zero is neutral. Report even smaller moves as INFO. MEDIUM material review if at least two books meet the per-stat absolute change: points 2, rebounds 1, assists 1, threes 0.5, PRA 2. Preserve earlier and later exact lines, Over/Under prices and last-update timestamps. Same-line odds moves are deferred.
- **Not observed in accepted close:** no observed row for a previously priced player anywhere in the closing archive (including non-core or invalid rows; punctuation/accent/case variants suppress only). Require at least two earlier valid markets per book, at least two distinct books, and for *every* earlier market in each supporting book at least three other earlier players with at least 80% of those exact peers still present in fresh paired quotes. Label HIGH **review priority**, not high injury probability. A closing CSV contains accepted rows only; a player might be missing due to the collector's rejected or unpaired rows. Without a per-event pre-filter presence manifest this is not a confirmed market withdrawal and is never an OUT. Insufficient peer coverage emits a warning, not a missing candidate. Missing core books are explicit warnings.
- **Team market upward cluster:** two or more distinct players on the same team with a material upward movement. Only when a unique contemporaneous prior forecast game and unique named player/team assignments agree; no inference from names alone. Count each player once, not each correlated market. Correlation, not evidence of an absent teammate or extra minutes.

All outputs are advisory JSON on stdout. No file writes (except user-directed shell redirection), API calls, automated alerts, live ingestion, eligibility changes or model overrides.

## Discovery replay (excluded from prospective confirmation)

December 27, 2026, two existing archived observations. Earlier `e3f57ed595bc45622794a6778e956ca2a7966448` around 4:52 PM ET; later `1a02fb8001e5dfe51eda57fdeaca03b27a503bed` around 5:42 PM ET, with verified 6 PM ET scheduled tips. Earlier archived CSV: 6,060 quote rows (seven games). Later archive: 4,126 rows (five games); the remaining two earlier games have no paired close in this specific bundle, NOT_COMPARABLE. Actual replay: **5 compared games, 697 comparable player/stat/book markets, 16 cross-book directional movements, 5 material movements, 0 not-observed candidates, 0 team clusters.** The counts are descriptive only, not injury outcomes or a profitable signal. Quote rows rejected during closing capture are recorded by the receipt, and cannot establish individual missing-market provenance. All 16 focused fixture tests passed locally; no full-repository CI claim.

Reproduce using pinned commits (read-only `git show`, no network collectors):

```bash
work=$(mktemp -d)
early=e3f57ed595bc45622794a6778e956ca2a7966448
close=1a02fb8001e5dfe51eda57fdeaca03b27a503bed
run=52163414389-1-slate-202612272300-2
git show "$early:data/raw/sportsbook_props_2026-12-27.csv" > "$work/early.csv"
git show "$early:predictions/pretip_2026-12-27.json" > "$work/forecast.json"
git show "$close:data/raw/closing_captures/2026-12-27/$run.csv" > "$work/close.csv"
git show "$close:data/tracking/closing_receipts/2026-12-27/$run.json" > "$work/receipt.json"
python market_availability_monitor.py --date 2026-12-27 --earlier "$work/early.csv" \
  --closing "$work/close.csv" --receipt "$work/receipt.json" --forecast "$work/forecast.json"
python -m unittest discover -s tests -p test_market_availability_monitor.py -v
```

No additional calls to the Odds API, no new subscription. No new CSV/JSON model evidence is checked in. The full pinned forecast replay matched the reduced identity-context replay exactly, apart from file hashes; only its date, generated time, game sides/tips and player/team fields are consumed. CLI hashes its supplied input files for replay identification.

## Validation before any integration

Next phase is prospective observation from 2026-12-28 onward with rules frozen. Compare against the independent dated final-availability audit and completed official/authorized box-score participation, maintaining distinct labels for confirmed pre-tip OUT, explicit DNP/zero-minute eligible roster presence, played, and unresolved/missing. An injury status alone is not a participation label and absence from a box score is not a DNP. Do not derive labels from market movements or mix post-tip evidence into pre-tip features. Match by verified team/game/player identity; keep unresolved cases and coverage denominators. Report precision, recall, false-alert counts/rates, unknown-label rate, comparative coverage by book/game, lead time to tip based on actual observation times (not actual withdrawal time), and uncertainty clustered by slate/game. Baseline: independent final injury audit alone; compare combined manual-review prompts against the same verified outcome set. Initial review minimum: 14 independent held-out slates and at least 30 verified availability changes, with label coverage and counts explicitly reported; if inadequate, stay in discovery. No claim of accuracy or deployment readiness until prospective labels exist. A future separately reviewed change may persist pre-filter market-presence metadata from the *already made* quote requests, retain daily/pre-tip vintages without overwriting, or expose a read-only Analytics panel. None of those runtime/publishing changes are in this draft.
