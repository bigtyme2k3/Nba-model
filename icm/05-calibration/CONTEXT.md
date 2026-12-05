# Calibration
**Read:** [edge calibration](../../calibrate_edges.py), [sizing](../../kelly_sizing.py), [readiness](../../nba_v1_readiness.py), [forward grading](../../forward_reconciler.py), [calibration tests](../../tests/test_edge_calibration.py).
**Evidence:** `models/edge_calibration.json`, `data/history/nba_forward_predictions.jsonl`, current family/epoch and readiness report.
**Process:** report sample counts, dated holdout, shrink/source and market baseline log loss/Brier. Use priced graded BET and PASS rows as appropriate to avoid selection bias; exclude pushes/voids where required. Insufficient or failed temporal validation falls back to market-only probabilities per current implementation. Do not loosen gates to produce picks.
**Impact:** calibration artifact changes affect probability, EV, sizing and verdicts; audit exact quotes and artifact IDs. Status requests are read-only; running a calibration fit can change active artifacts.

