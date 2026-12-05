# Decisions and lessons
## 2026-12-05 — ICM V1 overlay (proposed)
- Keep all Python, workflows, models, data, generated files and evidence in place. Use a system map and scoped Markdown contracts instead of a physical migration. Reason: protect import paths and current automation.
- Share policy through AGENTS.md and a thin Claude entry point. Actual source/config remains authoritative. No copied daily metrics or automatic context publishing in V1.
- Keep shadow research isolated; a favorable historical result or a lower MAE does not establish a priced advantage. See [V2 MC](../../docs/V2_MONTE_CARLO.md) and [rebound fade](../../research/REBOUND_FADE_RESEARCH.md).
- Distinguish near-tip price/forecast refresh from final advisory lineup audit and closing-market capture. See [pre-tip contract](../07-pretip/CONTEXT.md).
- Keep baseline feature lists distinct from extended candidates and preserve train/live feature semantics. See [game context research](../../research/GAME_BOX_MATCHUPS.md).

## Open work
- Independent review of this map and routing exercises; no merge until approved.
- Future optional generated index/link validation, only after a separate design review.
- Current research progress must be derived from dated reports; not inferred from this snapshot.

