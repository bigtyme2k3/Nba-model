import unittest
from unittest.mock import patch

from research.minutes_prop_replay import (POLICY, aggregate_reports, capture, fixed_quote_probability, grade,
                                          matches_archive, paired_mae_interval, summarize)


def fake_calibrate(raw, market):
    return market + .03 * (raw - market)


class FakeModel:
    def __init__(self):
        self.inputs = []

    def predict(self, x):
        self.inputs.append(x.to_dict('records')[0])
        return [float(x['minutes'].iloc[0] * .5 + x['usage'].iloc[0] * 10)]


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.player = {'player': 'A Player', 'projected_role': 'BENCH', 'injury_status': 'ACTIVE_OR_UNKNOWN',
                       'base_proj_min': 20, 'proj_min': 36}
        self.row = {'minutes': 36., 'usage': .2, 'roll5_minutes': 19.}
        self.quote = {'book_key': 'draftkings', 'side': 'OVER', 'line': 15.5, 'price': -110,
                      'sigma': 3., 'market_probability': .5}
        self.model = FakeModel()
        self.capture = capture(self.player, 'pts', self.row, tuple(self.row), self.model, 20., self.quote, fake_calibrate)

    def test_exact_feature_counterfactual_not_scaling(self):
        self.assertEqual(self.capture['minutes'], {'M0': 20, 'M1': 36, 'M2': 24})
        self.assertEqual(self.capture['predictions'], {'M0': 12, 'M1': 20, 'M2': 14})
        self.assertEqual([i['minutes'] for i in self.model.inputs], [20, 24])
        for row in self.model.inputs:
            self.assertEqual({k:v for k,v in row.items() if k!='minutes'}, {'usage':.2,'roll5_minutes':19.})
        self.assertEqual(self.row['minutes'], 36)
        self.assertEqual(self.capture['quote'], self.quote)

    def test_quote_side_is_fixed(self):
        self.assertGreater(self.capture['probabilities']['M1']['raw'], self.capture['probabilities']['M2']['raw'])
        u = fixed_quote_probability(20, dict(self.quote, side='UNDER'), fake_calibrate)
        self.assertAlmostEqual(u['raw'] + self.capture['probabilities']['M1']['raw'], 1, places=4)
        self.assertIsNone(fixed_quote_probability(20, dict(self.quote, sigma=0), fake_calibrate))

    def test_invalid_minutes_or_feature_absence_fail_closed(self):
        for row, feats in [(dict(self.row, minutes=34), tuple(self.row)), (self.row, ('usage',))]:
            self.assertIsNone(capture(self.player, 'pts', row, feats, self.model, 20, self.quote, fake_calibrate))
        self.assertIsNone(capture(dict(self.player, base_proj_min=float('nan')), 'pts', self.row, tuple(self.row), self.model, 20, self.quote, fake_calibrate))

    def test_reconstruction_requires_projection_and_quote_parity(self):
        p = self.capture['probabilities']['M1']
        original = {'pred':20, 'book_key':'draftkings', 'offer_side':'OVER','line':15.5,'odds':-110,
                    'market_probability':.5,'sigma':3,'raw_model_probability':p['raw'],'model_probability':p['calibrated']}
        self.assertTrue(matches_archive(self.capture, self.player, original))
        for key, value in [('pred',20.01),('odds',-115),('book_key','fanduel'),('model_probability',.99)]:
            self.assertFalse(matches_archive(self.capture, self.player, dict(original, **{key:value})))
        self.assertFalse(matches_archive(self.capture, dict(self.player, proj_min=35), original))

    def test_unpriced_is_projection_only(self):
        r = capture(self.player, 'pts', self.row, tuple(self.row), self.model, 20, None, fake_calibrate)
        self.assertTrue(matches_archive(r, self.player, {'pred':20,'book_key':None,'odds':None}))
        self.assertIsNone(r['probabilities']['M2'])

    def test_grade_unique_played_only_and_same_sample(self):
        d = '2026-12-28'
        common = {'game_date': d, 'game_id':'1', 'did_not_play':False, 'minutes':22, 'pts':14}
        b = [dict(common, home_away='home', team_location='Home', team_name='Team', player_name='A Player'),
             dict(common, home_away='away', team_location='Away', team_name='Team', player_name='B Player')]
        r = {**self.capture, 'game':'Away Team @ Home Team', 'date':d}
        rows, excluded = grade([r], b, d)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['win'], 0)
        m = summarize(rows)['PTS']
        self.assertEqual(m['M2']['mae'], 0)
        self.assertEqual(m['M1']['mae'], 6)
        self.assertEqual(m['M2']['priced_n'], 1)
        self.assertEqual(grade([r,r], b, d)[1], {'AMBIGUOUS_FORECAST':2})
        self.assertEqual(grade([r], [dict(b[0], did_not_play=True), b[1]], d)[1], {'NO_UNIQUE_PLAYED_BOX':1})

    def test_aggregate_never_falls_back_after_empty_latest_snapshot(self):
        r = {**self.capture, 'date':'2026-12-28','game':'Away @ Home','actual':14,'win':0}
        old = {'policy':POLICY,'eligible':False,'frozen_weight':.25,'date':r['date'],
               'game_keys':[r['game']],'archive_generated':'2026-12-28T20:00:00Z','rows':[r]}
        newer = dict(old, archive_generated='2026-12-28T21:00:00Z', rows=[])
        self.assertEqual(aggregate_reports([old])['graded'], 1)
        self.assertEqual(aggregate_reports([old,newer])['graded'], 0)
        self.assertEqual(aggregate_reports([old,old])['excluded_games'], {'AMBIGUOUS_LATEST_GAME':1})
        self.assertEqual(paired_mae_interval([r], 'M1')['status'], 'INSUFFICIENT_DATES')
        two_dates = paired_mae_interval([r,dict(r,date='2026-12-29')], 'M1')
        self.assertEqual(two_dates['ci95'], [-6,-6])

    def test_observer_opt_in_does_not_change_forecast(self):
        import daily_runner as dr
        home, away = 'Boston Celtics', 'Milwaukee Bucks'
        ctx = {'home_b2b':False, 'away_b2b':False, 'home_rest_days':2, 'away_rest_days':2,
               'season_game_num':10, 'month':12, 'home_game_num':10, 'away_game_num':10}
        profile = {'team':home,'pos':'G','projected_minutes':20,'mpg':20,'roll5_minutes':20,'usage':.2}
        posted = {'A Player':{'__team':home,'__offers':{'pts':[{'book_key':'draftkings','book':'DraftKings',
                    'line':15.5,'side':'OVER','price':-110,'no_vig_probability':.5}]}}}
        bundle = {'models':{'pts':{'features':['minutes','usage'],'model':FakeModel(),'residual_std':3}},'thresholds':{'pts':2.5}}
        opp = {'A Player':{'adjusted_minutes':36,'adjusted_usage':.2,'minutes_delta':16}}
        captured=[]
        def observer(*args):
            captured.append(capture(*args, fake_calibrate))
        with patch.object(dr, 'load_player_profiles', return_value={'A Player':profile}), patch.object(dr, 'prop_model_probability', side_effect=fake_calibrate):
            original=dr.run_props(home,away,ctx,bundle,posted,opp,availability_ready=False)
            replay=dr.run_props(home,away,ctx,bundle,posted,opp,availability_ready=False,minutes_replay_observer=observer)
        self.assertEqual(original,replay)
        self.assertEqual(len(captured),1)
        self.assertEqual(replay[0]['props']['pts']['block_reason'],'UNVERIFIED_INJURY_FEED')
        self.assertIsNone(replay[0]['props']['pts']['signal'])

if __name__ == '__main__':
    unittest.main()
