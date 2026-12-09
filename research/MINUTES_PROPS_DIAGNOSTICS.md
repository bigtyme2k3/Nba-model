# Minutes redistribution and props: diagnostics (read only)

Two exploratory diagnostics behind the [minutes V2 study](MINUTES_V2_STUDY.md) and the
structural challengers M3 / M5-lite. Archived data only, no model, calibration, workflow or
publication changes. Dates Oct 27–Dec 7/8, 2026; dependent observations; uncertainty is a
date-block bootstrap. These are discovery evidence, not confirmation.

## 1. Why V1 over-projects minutes — `minutes_double_count.py`

910 graded prop player-games that V1 boosted, 23 dates:

- Only about 31% of V1's boost shows up in actual minutes (date interval 25–37%). On these
  rows V1's bias is +3.1 min; the baseline's is −1.1 min.
- **Double-counting is real but partial.** 91% of boosts involve a donor who had already missed
  some of the recipient's last 5–10 games (median stale share 0.33). Fresh absences realise 44%
  of the boost, staler ones 24% (difference 0.21, interval 0.06–0.36).
- Removing only the stale part gives MAE 4.415, about the same as no redistribution (4.421).
  A 25% shrink gives 4.248.
- **Team budget is the larger cause.** Baselines of the players who actually played already
  sum to about 250 min with nobody out. Only about 13% of minutes left by absent recent
  regulars fit inside 240. This uses hindsight about who played, so it describes room; it is
  not a forecast.

Note: `minutes` in `data/processed/player_logs.csv` is the prior 5-game rolling mean
(`build_player_features.py`); actual minutes are in `actual_minutes`.

## 2. Do boosts cost anything on props? — `props_minutes_check.py`

7,759 graded pre-tip props (latest snapshot per date, game, player, stat), 23 dates; 51% had
a boost above half a minute (mean +4.5 min).

- **Stat projections for boosted players run 5.5% high** (interval 3.6–7.6%): points +1.4,
  PRA +1.3. Unadjusted players are unbiased (−0.1%). Scaling stats to baseline minutes
  overshoots the other way (−7.6%); a 25% boost leaves −4.3%.
- **Published probabilities are unaffected because they equal the market's.** The fitted
  `prop_price` shrink in `models/edge_calibration.json` is 0.0, so the model gets no weight.
- **The raw model leans further to OVER on boosted players**: overconfident by 8.8 points vs
  5.2 for unadjusted players (difference 3.6 points, interval −7.7 to +0.4).
- **Bets**: decisions rank on the raw probability. 58% of 480 graded bets were boosted players
  (65% of OVER bets) vs 51% of all props. Both groups win at about the market rate; return per
  unit −5.2% boosted vs −3.9% others, difference not distinguishable from zero.

Reading: fixing minutes would not change published prop probabilities while the shrink is 0,
but it removes a known OVER bias from the raw model that ranks bets and that calibration would
weigh if trust in the model is restored. Validate stat projections separately before any live
change.

## Commands
Run from the repository root:

```bash
python research/minutes_double_count.py --start 2026-10-27 --end 2026-12-07 [--rows-out rows.csv]
python research/props_minutes_check.py [--rows-out rows.csv]
```

Both print to stdout and write nothing unless `--rows-out` is given.
