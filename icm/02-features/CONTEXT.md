# Feature engineering and minutes
**Read:** [player features](../../build_player_features.py), [team features](../../build_team_features.py), [prop features](../../prop_features.py), [minutes calibration](../../minutes_calibration.py), [opportunity redistribution](../../opportunity_redistribution.py), [team availability](../../team_availability.py), [slate injuries](../../slate_injuries.py), [box matchups](../../team_box_matchups.py), [research notes](../../research/GAME_BOX_MATCHUPS.md).
**Inputs/outputs:** prior completed box scores + dated availability → processed features, rolling profiles, minutes/usage adjustments. Inspect status reports in `data/processed/`.
**Process:** verify historical/live feature parity, baseline coverage and missingness. Never use same-game outcome data; unresolved injuries cannot donate speculative minutes. Do not apply redistribution twice. Keep opt-in feature lists separate; skip only affected games where supported.
**Impact:** feature semantics may change model family IDs and invalidate comparability of prior calibration evidence. Test minutes, availability, context parity and V1 compatibility.

