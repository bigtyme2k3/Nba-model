import unittest
from datetime import date, datetime, timezone, timedelta
from pathlib import Path

import pandas as pd

from rotation_intelligence_study import RotationHistory, team_state, waterfill, statuses, run, identities_for, snapshot_bound, grade_identity_matches

DAY=date(2026,12,30)
TEAM='Boston Celtics'


def log_fixture():
    rows=[]
    # 12 complete regulation games, donor sits games 4–7, replacement gets 10 extra minutes.
    for j in range(12):
        dt=pd.Timestamp('2026-12-01')+pd.Timedelta(days=j)
        donor=j not in (4,5,6,7)
        vals={1:30,2:20,3:34,4:32,5:31,6:28,7:27,8:21,9:17} if donor else {2:30,3:38,4:36,5:35,6:32,7:29,8:23,9:17}
        assert sum(vals.values())==240
        for i,m in vals.items():
            rows.append(dict(game_id=j,game_date=dt,team=TEAM,player_id=str(i),key=f'p{i}',actual_minutes=m))
    return pd.DataFrame(rows)


def append_fixture(logs, source, **updates):
    # Construct independent records instead of concatenating datetime blocks
    # (pandas 2.1 can create a malformed block after DataFrame.assign).
    return pd.DataFrame.from_records(
        logs.to_dict("records") + [dict(row, **updates) for row in source.to_dict("records")]
    )


class RotationStudyTests(unittest.TestCase):
    def test_pair_shrink_and_cutoff(self):
        logs=log_fixture()
        h=RotationHistory(logs,DAY)
        p=h.pair(TEAM,'1','2')
        self.assertEqual((p['with_n'],p['without_n']),(8,4))
        self.assertAlmostEqual(p['raw_lift'],10)
        self.assertAlmostEqual(p['lift'],40/9)
        future=append_fixture(logs,logs.iloc[:9],game_date=pd.Timestamp(DAY),actual_minutes=45,game_id=99)
        self.assertEqual(p,RotationHistory(future,DAY).pair(TEAM,'1','2'))

    def test_incomplete_game_not_absence(self):
        logs=log_fixture()
        logs=logs[~((logs.game_id==4)&(logs.player_id=='3'))]
        self.assertEqual(RotationHistory(logs,DAY).pair(TEAM,'1','2')['without_n'],3)
        logs=logs[~((logs.game_id==5)&(logs.player_id=='3'))]
        self.assertIsNone(RotationHistory(logs,DAY).pair(TEAM,'1','2'))

    def test_trade_resets_same_team_history(self):
        logs=log_fixture()
        trade=append_fixture(logs,logs.iloc[:1],team='Miami Heat',game_date=pd.Timestamp('2026-12-08'),game_id=98)
        h=RotationHistory(trade,DAY)
        self.assertIsNone(h.pair(TEAM,'1','2'))

    def test_hard_caps_and_order_independence(self):
        self.assertEqual(waterfill(10,{'a':1,'b':1},{'a':2,'b':8}),{'a':2,'b':8})
        self.assertEqual(waterfill(10,{'b':1,'a':1},{'b':8,'a':2}),{'a':2,'b':8})
        self.assertEqual(sum(waterfill(100,{'a':1},{'a':2}).values()),2)

    def test_joint_allocation_same_budget_no_uncertain_receivers(self):
        h=RotationHistory(log_fixture(),DAY)
        base={1:30,2:20,3:30,4:30,5:30,6:26,7:26,8:21,9:17}
        identities={f'p{i}':(str(i),TEAM,b) for i,b in base.items()}
        a,b,meta=team_state(TEAM,identities,h,{'p1':'OUT','p3':'QUESTIONABLE'})
        self.assertEqual(meta['status'],'OK')
        self.assertGreater(meta['pairs'],0)
        self.assertAlmostEqual(meta['budget'],7.5)
        self.assertAlmostEqual(sum(a.values()),sum(b.values()))
        self.assertGreater(b['p2'],a['p2'])
        self.assertNotIn('p3',b)
        self.assertNotIn('p1',b)
        self.assertEqual(team_state(TEAM,identities,h,{'p1':'QUESTIONABLE'})[2]['budget'],0)
        self.assertEqual(team_state(TEAM,identities,h,{'p1':'CONFLICT'})[2]['budget'],0)

    def test_no_budget_for_long_absence(self):
        logs=log_fixture()
        absent=append_fixture(logs,logs[logs.game_id==4],game_date=pd.Timestamp('2026-12-13'),game_id=12)
        h=RotationHistory(absent,DAY)  # valid previous game, donor sat
        identities={f'p{i}':(str(i),TEAM,25) for i in range(1,10)}
        state=team_state(TEAM,identities,h,{'p1':'OUT'})[2]
        self.assertEqual(state['status'],'NO_NEW_OUT_DONOR')
        self.assertEqual(state['budget'],0)

    def test_multiple_donors_share_one_budget(self):
        h=RotationHistory(log_fixture(),DAY)
        ids={f'p{i}':(str(i),TEAM,25.) for i in range(1,10)}
        a,b,meta=team_state(TEAM,ids,h,{'p1':'OUT','p2':'OUT'})
        self.assertEqual(meta['donors'],2)
        self.assertAlmostEqual(meta['budget'],12.5)
        self.assertAlmostEqual(sum(a.values()),12.5)
        self.assertAlmostEqual(sum(b.values()),12.5)
        self.assertTrue(all(0<=v<=15 for v in b.values()))
        self.assertTrue(all(k not in b for k in ('p1','p2')))

    def test_no_pair_data_same_allocation(self):
        # No supported without-games: both arms must be identical.
        logs=log_fixture()
        logs=logs[~logs.game_id.isin([4,5,6,7])]
        h=RotationHistory(logs,DAY)
        ids={f'p{i}':(str(i),TEAM,25) for i in range(1,10)}
        a,b,meta=team_state(TEAM,ids,h,{'p1':'OUT'})
        self.assertEqual(meta['status'],'OK')
        self.assertEqual(a,b)
        self.assertEqual(meta['pairs'],0)

    def test_status_provenance_and_conflicts(self):
        ids={'p1':('1',TEAM,30)}
        taken=datetime(2026,12,30,20,tzinfo=timezone.utc)
        base=dict(key='p1',player='p1',team='',player_id='',severity='OUT',game_date=str(DAY),scraped_at='2026-12-30T19:00:00+00:00')
        self.assertEqual(statuses(pd.DataFrame([base]),ids,DAY,taken),{'p1':'OUT'})
        self.assertEqual(statuses(pd.DataFrame([base,dict(base,severity='PROBABLE')]),ids,DAY,taken),{'p1':'CONFLICT'})
        for invalid in (dict(base,scraped_at='2026-12-30T20:01:00+00:00'),dict(base,team='MIA'),dict(base,player_id='2'),dict(base,player_id='invalid'),dict(base,game_date='2026-12-29')):
            self.assertEqual(statuses(pd.DataFrame([invalid]),ids,DAY,taken),{'p1':'CONFLICT'})

    def test_duplicate_profile_aliases_and_snapshot_precision(self):
        logs=log_fixture()
        alias=append_fixture(logs,logs.iloc[:1],key="alias",game_id=99,game_date=pd.Timestamp("2026-12-13"))
        h=RotationHistory(alias,DAY)
        profiles=pd.DataFrame([dict(key=k,player_id="1",team=TEAM,projected_minutes=30) for k in ("p1","alias")])
        self.assertEqual(identities_for(profiles,h),{})
        t=datetime(2026,12,30,20,tzinfo=timezone.utc)
        self.assertEqual(snapshot_bound(t,Path("arch.csv.gz")),t+timedelta(seconds=1))
        self.assertEqual(snapshot_bound(t,Path("daily.csv")),t)

    def test_grade_matches_full_team_not_abbreviation(self):
        box=dict(player_id='1',team_name='Warriors',team_location='Golden State',team_abbr='GS')
        ident=('1','Golden State Warriors',30)
        self.assertTrue(grade_identity_matches(ident,[box],ident[1]))
        self.assertFalse(grade_identity_matches(ident,[box],'Los Angeles Lakers'))
        self.assertFalse(grade_identity_matches(ident,[dict(box,player_id='2')],ident[1]))
        self.assertFalse(grade_identity_matches(ident,[box,box],ident[1]))

    def test_date_boundary(self):
        for start,end in [(date(2026,12,12),date(2026,12,31)),(DAY,DAY),(date(2026,12,11),date(2026,12,12))]:
            with self.assertRaises(ValueError):
                run(start,end)


if __name__=='__main__':
    unittest.main()
