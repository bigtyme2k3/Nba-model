# Prediction engine
**Read:** [daily runner](../../daily_runner.py), [spread](../../spread_model.py), [totals](../../totals_model.py), [props](../../props_model.py), [game markets](../../game_markets.py), [diagnostics](../../prediction_diagnostics.py), [publication](../../model_publication.py), [game promotion](../../game_model_promotion.py).
**Inputs/outputs:** prior-only features, active model bundles in `models/`, dated market observations → `predictions/predictions_YYYY-MM-DD.json` (verify actual date and fields).
**Process:** separate predicted stat/margin from probability, quote and verdict. Validate family/hash, coverage, live/training parity and missing data. V2 shadow projection is not decision authority.
**Impact:** prediction schema changes affect forward/execution ledger, calibration, dashboard and tests. Never train or publish a new champion solely to troubleshoot today's forecasts.

