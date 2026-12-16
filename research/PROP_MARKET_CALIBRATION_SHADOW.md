# V1 prop-stat probability calibration (offline challenger)

## Why this is new

`calibrate_edges.py` fits one pooled `prop_price` market-anchor weight across all
priced V1 prop stats. `top10_calibration.py` (PR #30) evaluates the strongest
opinions and their pooled shrink. V2 Monte Carlo's price research and shadow
evaluation report per-stat scores, but do not fit a separate V1 market-anchor
weight for each stat. This challenger adds that missing decomposition without
altering any of those consumers.

## Reproduce without network access

From the repository root, with the current family/epoch calibration artifact
and forward ledger available:

```bash
python -m research.prop_market_calibration_shadow \
  --as-of 2026-12-15T08:36:54.708900Z > /tmp/prop-market-shadow.json
python -m unittest discover -s tests -p 'test_prop_market_calibration_shadow.py'
```

As-of is explicit and timezone-aware. The CLI reads the active calibration only
to identify the model family and epoch; it writes JSON to stdout only. The
report includes the source file SHA-256 values. Do not redirect it over an
active model artifact. No API requests, outcome reconciliation, training of stat
prediction models, new signals, wagers, calibration publication, or workflow
dispatch are performed.

## Candidate and evidence

- Same-family and current-epoch first-observed exact sportsbook PROP rows
  (BET and PASS) from FanDuel, DraftKings and Fanatics. Reject invalid prices,
  probabilities, missing identity, non-pregame timestamps and wrong ET dates.
  An unsettled or later-graded row retains its forecast timestamp and is not
  scored or used as a training outcome.
- Reuse the existing maximum-likelihood shrink fit, separately for PTS, REB,
  AST, THREES, PRA, and a pooled reference: `p = market + shrink * (raw - market)`.
  The grid is 0..1 in steps of .01. Positive blends use the existing prop cap;
  zero shrink returns the actual market probability exactly.
- Minimum prior training evidence per market: 200 recorded binary outcomes on
  five dates. Fixed chronological 80/20 split and expanding whole-slate
  walk-forward replay. Training must be from a strictly earlier date AND
  graded before the earliest first-observed forecast of the test slate.
  Each evaluation scores all eligible arms on identical rows.
- Brier and log loss (lower better) for market, raw, pooled, and per-stat
  probabilities. Separate research BET subset; counts, fold cutoff,
  fitted weight, skipped rows, and paired date-block confidence intervals.
- No improvement is claimed when candidate and baseline tie at weight zero.
  Nonzero positive results are exploratory, with at least 50 evaluation rows
  and three dates required for a descriptive status. Five stat comparisons
  are not adjusted for multiple testing.

## Boundary

These are retrospective shadow replays of a ledger already inspected during
model research, not independently published pregame challenger predictions
or a fresh untouched holdout. No result is promotion-eligible. Before considering
a change to V1, freeze the experimental policy and collect independently
timestamped future forecasts, evaluate proper scores on unseen dates using
the stricter promotion criteria, and obtain owner approval. Keep the current
calibration, decision gates and scheduled workflows untouched.
