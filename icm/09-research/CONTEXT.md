# Shadow research registry
Read source methodology and latest dated output before any claim about progress. This registry describes implementations, not current results or proven edges.

| Experiment | Source of truth | Boundary |
| --- | --- | --- |
| V2 challenger / DuckDB | [V2 README](../../v2/README.md) | shadow projections only |
| Monte Carlo | [methodology](../../docs/V2_MONTE_CARLO.md) | strict gate; no V1 authority |
| Team context / game box matchups | [methodology](../../research/GAME_BOX_MATCHUPS.md) | isolated candidates; publication gate |
| Minutes challengers M2 / M3 / M5-lite / M5b / M5c | [V2 shrink](../../research/MINUTES_V2_STUDY.md), [structural](../../research/MINUTES_STRUCTURAL_STUDY.md) | read-only; prospective from Dec 9 (M2), Dec 10 (M3, M5), Dec 11 (M5b) and, Dec 12 (M5c, damped two-sided adjustment; merged Dec 9 UTC) |
| M2 downstream prop replay | [fixed-input replay](../../research/MINUTES_PROP_REPLAY.md) | offline only; exact archived V1 parity and paired stat/probability comparisons; no V1 authority |
| Usage-only factorial replay | [usage ablation](../../research/USAGE_PROP_REPLAY.md) | archived fixed-input comparison; no live usage/model authority |
| Historical first-absence usage residual | [M2H replay](../../research/HISTORY_USAGE_REPLAY.md) | offline only; prior-only pair evidence; no V1 authority |
| Stat-specific opportunity residual | [M2O replay](../../research/STAT_OPPORTUNITY_REPLAY.md) | offline output residual only; no historical feature substitution or V1 authority |
| Elementary opportunity rate validation | [rate windows](../../research/OPPORTUNITY_RATE_VALIDATION.md) | offline count forecasts; observed-minutes oracle diagnostic only |
| Rebound fade | [preregistered protocol](../../research/REBOUND_FADE_RESEARCH.md) | discovery Nov 19–20 excluded from prospective confirmation |
| Historical markets / streaks / fade | [methodology](../../docs/NBA_MARKET_RESEARCH.md) | independent; paid access/score coverage blockers |
| JEV | [shadow workflow](../../.github/workflows/jev-shadow.yml), [code](../../jev_shadow.py) | inspect protocol and actual evidence; no assumed promotion |

**Process:** register hypothesis, discovery cutoff, frozen decision rule, data/quote coverage, comparison baseline, holdout dates, uncertainty by date/game, known blockers and explicit review gate. Report unsuccessful experiments too. Do not use discovery evidence as confirmation; do not alter V1, spend paid credits or promote automatically.
**Output:** keep actual results in each existing research location; link rather than duplicate. For new experiments use [protocol template](EXPERIMENT_TEMPLATE.md).

