# Decisions and lessons
## 2026-12-05 — ICM V1 overlay (proposed)
- Keep all Python, workflows, models, data, generated files and evidence in place. Use a system map and scoped Markdown contracts instead of a physical migration. Reason: protect import paths and current automation.
- Share policy through AGENTS.md and a thin Claude entry point. Actual source/config remains authoritative. No copied daily metrics or automatic context publishing in V1.
- Keep shadow research isolated; a favorable historical result or a lower MAE does not establish a priced advantage. See [V2 MC](../../docs/V2_MONTE_CARLO.md) and [rebound fade](../../research/REBOUND_FADE_RESEARCH.md).
- Distinguish near-tip price/forecast refresh from final advisory lineup audit and closing-market capture. See [pre-tip contract](../07-pretip/CONTEXT.md).
- Keep baseline feature lists distinct from extended candidates and preserve train/live feature semantics. See [game context research](../../research/GAME_BOX_MATCHUPS.md).

## 2026-12-05 — independent review revisions
- External dispatchers and queue behavior belong in the [operations contract](../00-control/OPERATIONS.md); current owner-side task definitions remain to be verified. Three observed final-audit runs had skipped publication; a green workflow alone is not successful capture.
- DATA_COLLECTION is a research tier, not qualified edge. VALIDATED/PASSED with zero shrink is market-equivalent for priced props; read weight and tier before reporting.
- Monday training does not bypass artifact publication: all three entry points call [model_publication](../../model_publication.py). Spread/totals call game_model_promotion evaluation internally. The actual risk is an approved changed family losing comparable calibration evidence, not an ungated retrain. See [calibration](../05-calibration/CONTEXT.md).
- Static MC studies/parameters and daily shadow evidence serve different purposes. Check their individual dates.
- Documentation links now have a manual validation procedure; adding automatic CI is a separately scoped executable/workflow change.
- 2026-12-05: readiness/promotion evidence counts QUALIFIED-tier BETs only. Before this, all 211 current-family BETs were DATA_COLLECTION picks and satisfied the bet-count and Brier checks with zero qualified bets. DATA_COLLECTION results stay reported separately (readiness `data_collection`, CLV `by_bet_tier`).

## Open work
- Independent re-review of revised map and routing exercises; no merge until approved.
- Owner-side dispatcher inventory (names, schedules, overrides, private prompt location) and approval of any future final-audit reliability/queue changes.
- Future optional automated link validation, only after separate design review.
- Current research progress must be derived from dated reports; not inferred from this snapshot.
