# Control and governance
**Read:** [README](../../README.md), [readiness gate](../../nba_v1_readiness.py), [publication gate](../../model_publication.py), [game promotion](../../game_model_promotion.py), [forward ledger](../../forward_ledger.py).
**Evidence:** `data/tracking/nba_v1_readiness.json` (check date/epoch and model families), actual artifact metadata.
**Process:** distinguish data/model health, readiness for forward testing and production readiness. Read constants from the live gate; audited defaults include 200 priced forward bets, 100 prop bets, ROI >=1%, Brier <=0.245, 100 matched closes and >=50% beat-close rate; other checks also apply. Do not interpret these as sufficient by themselves.
**Output:** dated status with failed gates, sample and blocker; no policy mutations.
**Boundary:** V1 research only; no promotion or evidence reset without explicit approval. Avoid copying live status into this file.

