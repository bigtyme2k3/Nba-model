# Results and evidence
**Read:** [forward ledger](../../forward_ledger.py), [forward reconciliation](../../forward_reconciler.py), [execution ledger](../../execution_ledger.py), [execution reconciliation](../../execution_reconciler.py), [CLV reconciliation](../../clv_reconciler.py), [results tracker](../../results_tracker.py), [pending reconciliation](../../reconcile_pending.py), [overnight workflow](../../.github/workflows/overnight_reconcile.yml).
**Inputs:** immutable timestamped forecasts/quotes plus observed box scores and exact-book closes. Missing outcomes stay pending; DNP voids and pushes follow the relevant grading policy.
**Process:** compare active family and epoch, distinguish forward/near-tip/closing evidence, priced vs consensus, hypothetical units vs actual bets, report sample, ROI, calibration, coverage and matched CLV. Match exact book/player/stat/side. Preserve historical cohorts without relabeling as current.
**Output:** dated, reproducible read-only analysis; do not reset, rewrite or reconcile live evidence without authorization.

