import csv
import json
import tempfile
import unittest
from pathlib import Path
from research.prediction_accuracy_audit import (
    block_delta, exact_market_probability, possessions, prior_cutoff, prior_shooting,
    prior_team, probability_summary, prop_rows, team_game_index, total_components,
    total_audit, three_summary,
)

class AccuracyAuditTests(unittest.TestCase):
    def test_estimated_possessions_and_components_close(self):
        r={'field_goals_attempted':90,'offensive_rebounds':10,'turnovers':12,'free_throws_attempted':20}
        self.assertAlmostEqual(possessions(r),100.8)
        self.assertIsNone(possessions({}))
        v=total_components(220,98,2.2,103,245)
        self.assertAlmostEqual(sum(v[k] for k in ('pace_component','efficiency_component','proxy_minus_model')),25)

    def test_prior_team_strict_cutoff(self):
        hist={'x':[(f'2026-12-{i:02d}',str(i),100.,1.1,1.2) for i in range(1,12)]}
        hist['x'].append(('2026-12-12','12',999.,9.,9.))
        self.assertAlmostEqual(prior_team(hist,'x','2026-12-12')[0],100.)
        self.assertIsNone(prior_team(hist,'x','2026-12-05'))
        self.assertEqual(prior_cutoff('2026-12-20','2026-12-20T02:00:00Z'),'2026-12-19')

    def test_shooting_strict_prior_same_team_and_sample(self):
        h=[{'game_date':f'2026-12-{i:02d}','team_abbr':'A','minutes':'20','threes_att':'4','threes_made':'2'} for i in range(1,7)]
        h.extend([{'game_date':'2026-12-07','team_abbr':'B','minutes':'30','threes_att':'50','threes_made':'50'},
                  {'game_date':'2026-12-08','team_abbr':'A','minutes':'30','threes_att':'50','threes_made':'50'}])
        self.assertEqual(prior_shooting({'1':h},{'player_id':'1','team_abbr':'A'},'2026-12-08'),(.2,.5))
        self.assertIsNone(prior_shooting({'1':h[:4]},{'player_id':'1','team_abbr':'A'},'2026-12-08'))

    def test_probability_metrics_oriented_over(self):
        q=probability_summary([{'date':'2026-12-20','raw_over':.8,'market_over':.6,'over':0}])
        self.assertAlmostEqual(q['raw']['brier'],.64)
        self.assertAlmostEqual(q['market']['brier'],.36)
        self.assertIsNone(q['raw_minus_market_log_loss_ci']['ci95'])
        self.assertAlmostEqual(exact_market_probability(-110,-110),.5)

    def test_whole_date_bootstrap_deterministic(self):
        rows=[{'date':'a','x':-1},{'date':'a','x':-1},{'date':'b','x':2}]
        a=block_delta(rows,lambda r:r['x']);b=block_delta(rows,lambda r:r['x'])
        self.assertEqual(a,b);self.assertEqual(a['difference'],0);self.assertEqual(a['ci95'],[-1,2])

    def test_team_box_unique_pair(self):
        common={'game_date':'2026-12-20','game_id':'1','field_goals_attempted':'90','offensive_rebounds':'10','turnovers':'12','free_throws_attempted':'20','points':'100'}
        a={**common,'team_location':'City','team_name':'A','home_away':'away'}
        h={**common,'team_location':'City','team_name':'B','home_away':'home','points':'110'}
        pairs,_=team_game_index([a,h]);self.assertEqual(len(pairs),1);self.assertEqual(next(iter(pairs.values()))['home_points'],110)
        pairs,_=team_game_index([a,h,h]);self.assertFalse(pairs)

    def fixture(self, root, overrides=None, duplicate=False):
        date='2026-12-20';raw=root/'data/raw';ex=root/'data/tracking/execution_daily';raw.mkdir(parents=True);ex.mkdir(parents=True)
        fields=['game_date','game_id','team_location','team_name','team_abbr','home_away','player_id','player_name','minutes','did_not_play','threes_made','threes_att']
        with (raw/f'result_player_box_{date}.csv').open('w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerow(dict(zip(fields,[date,'1','City','A','A','away','1','Shooter','25','False','2','5'])));w.writerow(dict(zip(fields,[date,'1','City','B','B','home','2','Other','25','False','0','0'])))
        r={'date':date,'model_family_id':'family','evidence_epoch':'epoch','capture_class':'PRETIP_EXECUTION','execution_generated_at_utc':'2026-12-20T19:00:00Z','commence_time':'2026-12-20T20:00:00Z','market':'PROP','ranking_key':'key','game':'City A @ City B','player':'Shooter','stat':'THREES','side':'UNDER','line':1.5,'projection':2.1,'actual':2,'outcome':'LOSS','raw_model_probability':.35,'market_probability':.5,'odds':-110,'opposite_odds':-110,'sportsbook_key':'draftkings','market_source':'the-odds-api','projected_minutes':25}
        r.update(overrides or {})
        (ex/f'{date}.json').write_text(json.dumps({'rows':[r,r] if duplicate else [r]}));return date

    def test_prop_side_alignment_and_no_writes(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);d=self.fixture(root); before={str(p):p.read_bytes() for p in root.rglob('*') if p.is_file()}
            rows,exc=prop_rows(root,[d],'family','epoch',{});self.assertEqual(len(rows),1);self.assertFalse(exc)
            self.assertAlmostEqual(rows[0]['raw_over'],.65);self.assertEqual(rows[0]['over'],1)
            self.assertEqual(three_summary(rows)['raw_direction_rate'],1)
            self.assertEqual(before,{str(p):p.read_bytes() for p in root.rglob('*') if p.is_file()})

    def test_reject_stale_mismatch_push_and_duplicates(self):
        cases=[({'evidence_epoch':'old'},False,'wrong_family_date_or_timestamp'),({'execution_generated_at_utc':'2026-12-20T20:00:00Z'},False,'wrong_family_date_or_timestamp'),({'actual':3},False,'box_mismatch_or_push'),({'outcome':'WIN'},False,'outcome_mismatch'),({'market_probability':.7},False,'market_probability_quote_mismatch'),({'outcome':'PUSH'},False,'nonbinary_or_pending_outcome'),({},True,'ambiguous_key')]
        for overrides,dup,reason in cases:
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as t:
                root=Path(t);d=self.fixture(root,overrides,dup);rows,exc=prop_rows(root,[d],'family','epoch',{})
                self.assertEqual(rows,[]);self.assertIn(reason,exc)

    def test_totals_use_ledger_timestamps_and_archived_vacancy(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); ledger=root/'data/history'; ledger.mkdir(parents=True)
            entry={'date':'2026-12-20','phase':'EARLY','game':'City A @ City B','recorded_at_utc':'2026-12-20T18:01:00Z','prediction_generated_at':'2026-12-20T18:00:00Z','tip':'2026-12-20T20:00:00Z','pred_total':220,'market_total':225,'injury_feed_healthy':True,'home_vac_minutes':20,'away_vac_minutes':15}
            late={**entry,'phase':'ADJUSTED','recorded_at_utc':'2026-12-20T20:01:00Z'}
            (ledger/'nba_game_predictions.jsonl').write_text(json.dumps(entry)+'\n'+json.dumps(late)+'\n')
            from research.prediction_accuracy_audit import norm
            pairs={('2026-12-20',norm(entry['game'])):{'home':'b','away':'a','poss':100,'home_points':110,'away_points':120}}
            hist={team:[(f'2026-12-{i:02d}',str(i),99,1.1,1.1) for i in range(1,11)] for team in ('a','b')}
            report=total_audit(root,['2026-12-20'],pairs,hist)
            self.assertEqual(report['early']['summary']['forecast']['n'],1)
            self.assertEqual(report['early']['vacancy_splits']['30_or_more']['forecast']['n'],1)
            self.assertEqual(report['adjusted']['summary']['forecast']['n'],0)
            self.assertEqual(report['excluded'],{'ambiguous_or_posttip_game_forecast':1})

    def test_missing_date_coverage(self):
        with tempfile.TemporaryDirectory() as t:
            rows,exc=prop_rows(Path(t),['2026-12-20'],'family','epoch',{})
            self.assertEqual(rows,[]);self.assertEqual(exc,{'missing_date_inputs':1})

if __name__=='__main__': unittest.main()
