# Monte Carlo and V2 simulation
**Read:** [V2 README](../../v2/README.md), [Monte Carlo methodology](../../docs/V2_MONTE_CARLO.md), [engine](../../v2/simulation/engine.py), [probabilities](../../v2/simulation/probabilities.py), [shadow](../../v2/simulation/shadow.py), [gate](../../v2/simulation/gate.py).
**Evidence:** `data/history/nba_mc_shadow_forecasts.jsonl`, `data/tracking/v2_mc_shadow_report.json`, `data/tracking/v2_mc_validation.json`, `data/simulation/lab_today.json`. Check presence and dates.
**Process:** compare V1 normal, V2 normal and simulation shape on paired rows; inspect Brier, log loss, PIT, coverage, EV uncertainty and strict holdout gate. Historical pseudo-lines are not real-price profitability evidence. Preserve parameter digest, prediction ID and pre-tip timestamp. Separate Novig research from V1 books.
**Output:** shadow report only. Never modify V1 qualification, calibration or ledger. A model that beats another model may still lose to the market.

