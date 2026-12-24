# Prediction accuracy audit (offline research)

Purpose: diagnose numerical prediction errors independently of betting qualification and evaluate raw probabilities independently of the active market anchor. This is discovery, not a new live model or a new calibration fit. Do not promote, edit active weights, change odds calls or schedule this script automatically.

## Inputs and reproducibility

Pin an existing repository commit. Use the current-season final team/player box archives, dated final player-box files and `execution_daily` snapshots; select explicit completed Eastern dates, active prop family and evidence epoch. Read `data/history/nba_game_predictions.jsonl` directly rather than the mutable dated prediction file or truncated dashboard history. The audit checks that each game/phase is unique and was recorded and generated before tip. Prop observations must be unique, pre-tip execution records of the explicit family/epoch, exact priced supported-book quotes with both sides (market probability must match the two-price no-vig calculation within rounding tolerance), binary graded outcomes, and independently match the final player box. No pending, void, tied or conflicting actuals are treated as graded outcomes. Historical corrections may differ from what was available before tip. Exact pre-tip execution is not first-observed or closing evidence.

```bash
python research/prediction_accuracy_audit.py --start 2026-12-14 --end 2026-12-20 \
  --family 705947d1fed79a1a9f1ae95ec678d0e35882864f55a099b90638ecd0831542ff \
  --epoch NBA_V1_CLEAN_2026-10-27
python -m unittest discover -s tests -p test_prediction_accuracy_audit.py -v
```

Outputs JSON to stdout only. Date coverage records missing inputs and actual matched counts; the absence of archive data does not establish no scheduled games. No API calls, training, model/evidence updates, or dollar amounts. Files are not written by the script.

## Totals: possession and efficiency bridge

For each matchup, construct a simple prior proxy with each team's last ten completed games, using dates strictly earlier than both the Eastern forecast date and the slate date. The estimated possessions formula is `FGA - OREB + TOV + 0.44*FTA` (same estimator as `build_team_features.py`). P0 is the mean of the two teams' prior possessions; E0 is the sum of matchup expected points per possession (each offense averaged with its opponent defense) using prior mean rates. P1 is mean actual estimated possessions and E1 is actual total/P1. Define:

- Pace/volume: (P1-P0) * (E0+E1)/2
- Efficiency: (E1-E0) * (P0+P1)/2
- Proxy/model gap: P0*E0 - archived forecast

The components add to actual minus forecast. They are **arithmetic relative to a reconstructed proxy**, not causal attribution or the original model's latent predictions. Possessions per game include overtime; team box estimates are approximate. Report EARLY and ADJUSTED separately. Separate archived healthy-feed vacancy under 30 vs at least 30 minutes (exploratory cut, not a selection rule), as well as hindsight matched-player minutes MAE; the latter is conditional on playing and retained props, not complete rotation accuracy. Do not infer an injury effect from the subgroup differences.

## Three-pointers: volume and conversion

Report the V1 point forecast versus the line on matched graded observations; directional accuracy excludes projection ties. The line is a threshold, not necessarily a fair estimate of the mean. Show error by the fixed line categories (<=0.5, 1.5, >=2.5, other). For an exploratory diagnostic, use up to 10 same-player/same-team prior played games (at least 5 games, 100 minutes, 10 attempts), strictly earlier Eastern dates, to obtain pooled 3PA/min and 3PM/3PA; multiply forecast minutes by attempts/minute and conversion. Decompose observed minus V1 into (actual attempts - prior forecast attempts)*prior conversion, actual makes - actual attempts*prior conversion, and prior proxy - V1 forecast. Actual attempts and shooting percentage are hindsight diagnostic values, never predictive inputs. The simple prior-rate projection is a discovery comparator, not a replacement or a frozen candidate.

## Raw calibration

Orient exact selected-side probabilities to OVER; derive observed direction from independently matched final results. Report raw vs no-vig market Brier and log loss, by stat and date, reliability bins and paired date-block intervals (2,000 seeded whole-date draws). Score all retained eligible BET/PASS observations, not selected winners. This measures the unmodified raw forecast and duplicates no calibration fit from draft PR #51. No estimated blend or threshold changes. Dates are correlated; short windows and their intervals are descriptive, not confirmation.

## Next research gate

Treat all dates examined through Dec 20 as discovery for new hypotheses. Future research should predeclare candidate and controls before unseen dates, compare on the same eligible observations, track complete coverage and date-block uncertainty, avoid tuning on the future block, and require manual review under ICM governance. The two already-frozen experiments retain their existing protocols: `minutes_v2_study.py` and draft PR #56. Keep these independent. Do not infer a market edge from point MAE or raw directional accuracy.
