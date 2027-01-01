# Data collection
**Read:** [collect_stats](../../collect_stats.py), [merge_data](../../merge_data.py), [season filters](../../season_filters.py), [teams](../../teams.py), [odds](../../scrape_odds.py), [priced props](../../scrape_sportsbook_props.py), [injuries](../../scrape_injuries.py), [scores](../../scrape_scores.py), [quota](../../odds_quota.py), [daily workflow](../../.github/workflows/daily_pipeline.yml).
**Inputs/outputs:** hoopR and ESPN box scores, Odds API quote observations, injury/referee feeds → `data/raw/` → `data/processed/`. Exact V1 books: FanDuel, DraftKings, Fanatics.
**Process:** inspect date, identifiers, freshness, paired side/line/price, coverage, join cardinality and quota before blaming a model. Historical hoopR ending-year differs from ESPN current season start-year; normalize internally from game date. Exclude preseason/all-star from training.
**Impact:** changes flow to feature builders, model training, qualification and reconciliation. Never spend credits or overwrite cached evidence just for an audit; use fixtures and read-only artifacts.


Shared player registry prototype: [offline protocol](../../research/PLAYER_REGISTRY.md) and [implementation](../../player_registry.py). Historical and reviewed roster/transaction evidence provide identity/team candidates, not verified current availability; no live ingestion or model authority.
