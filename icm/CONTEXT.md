# NBA ICM V1 — system map

Purpose: route maintainers to the smallest relevant context, source and evidence, not replace Python or GitHub Actions. Adapted from [ICM Architect's System Map](https://github.com/RinDig/icm-architect). This is a documentation-only overlay; numbered folders are navigation order, not an executable pipeline.

Snapshot baseline: `a4171753db886058572e96d4905435698277fecc`, audited 2026-12-05. Source files remain in their original locations. Current code, workflow YAML, versioned configuration and dated reports outrank summaries. If they disagree, report the discrepancy; do not silently alter behavior.

## Routing
- Governance, promotion, external scheduling and run history: [00-control](00-control/CONTEXT.md)
- Missing data, odds, quota, identifiers: [01-data](01-data/CONTEXT.md)
- Minutes, rotations, features and leakage: [02-features](02-features/CONTEXT.md)
- Predictions and game/prop model logic: [03-predictions](03-predictions/CONTEXT.md)
- Monte Carlo and V2 simulations: [04-simulation](04-simulation/CONTEXT.md)
- Calibration, readiness and model weights: [05-calibration](05-calibration/CONTEXT.md)
- No qualifying bets, exact quotes, portfolio rules: [06-qualification](06-qualification/CONTEXT.md)
- Pre-tip refresh, final lineup checks and closing prices: [07-pretip](07-pretip/CONTEXT.md)
- Grading, CLV, results and reconciliation: [08-results](08-results/CONTEXT.md)
- Experiments and shadow research: [09-research](09-research/CONTEXT.md)
- Dashboard or dated publication problems: [10-dashboard](10-dashboard/CONTEXT.md)
- Changes, testing and review: [11-development](11-development/CONTEXT.md)
- Durable decisions and unresolved work: [12-knowledge](12-knowledge/CONTEXT.md)

Read the relevant contract, inspect the referenced live files, trace downstream impacts, and report the commit/date/source used. For today's status, read the newest dated artifact and verify its slate date, coverage, model family, evidence epoch and timestamps. Missing is unknown, never zero. No copied daily metrics are maintained here.

## Movement map
Collectors → raw/processed data → prior-only features → V1 models → quote qualification → prediction payload → immutable forward ledger → reconciliation/calibration/readiness. Pre-tip execution and closing captures are separate evidence streams. V2/MC annotate or compare in shadow only. Final availability publishes an independent advisory audit. Dashboard reads dated outputs; it must not invent or re-label stale predictions.

GitHub Actions executes runtime jobs; external dispatchers also initiate runs. See [dispatch and run-history contract](00-control/OPERATIONS.md). Read actual workflow inputs and job history, not just YAML defaults or cron schedules. GitHub cron is not a delivery guarantee.
