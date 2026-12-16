import unittest
from research.passing_tracking_audit import audit


class PassingTrackingAuditTest(unittest.TestCase):
    def setUp(self):
        self.date = "2026-12-15"
        self.t = dict(game_date=self.date, gp="1", player_name="Test Pláyer", team_abbr="SAS",
                      minutes="31", ast="4", potential_ast="8", passes_made="40", passes_received="30")
        self.b = dict(game_date=self.date, player_name="Test Player", team_abbr="SA",
                      game_id="game", player_id="id", did_not_play="False", minutes="31", ast="4")

    def run_audit(self, t=None, b=None):
        return audit([self.t] if t is None else t, [self.b] if b is None else b, self.date)

    def test_verified_name_alias(self):
        r = self.run_audit(t=[dict(self.t, player_name='Bobby Portis Jr.')], b=[dict(self.b, player_name='Bobby Portis')])
        self.assertEqual(r['status'], 'VALIDATED')
        r = self.run_audit(t=[dict(self.t, player_name='Other Player Jr.')], b=[dict(self.b, player_name='Other Player')])
        self.assertEqual(r['status'], 'BLOCKED')

    def test_valid(self):
        r = self.run_audit()
        self.assertEqual(r['status'], 'VALIDATED')
        self.assertEqual(r['rows'][0]['conversion'], .5)
        self.assertEqual(r['rows'][0]['player_id'], 'id')

    def test_impossible_conversion(self):
        r = self.run_audit(t=[dict(self.t, potential_ast='3')])
        self.assertEqual(r['status'], 'VALIDATED_WITH_EXCLUSIONS')
        self.assertIsNone(r['rows'][0]['conversion'])
        self.assertEqual(r['conversion_exclusions'][0]['reason'], 'ASSISTS_EXCEED_POTENTIAL')

    def test_zero_denominator(self):
        r = self.run_audit(t=[dict(self.t, ast='0', potential_ast='0')], b=[dict(self.b, ast='0')])
        self.assertEqual(r['conversion_exclusions'][0]['reason'], 'ZERO_POTENTIAL')
        self.assertIsNone(r['rows'][0]['conversion'])

    def test_missing_and_conflicting_records_fail_closed(self):
        for t in ([], [dict(self.t, ast='5')], [dict(self.t, minutes='32')],
                  [dict(self.t, player_name='Someone Else')], [self.t, self.t],
                  [dict(self.t, game_date='2026-12-14')], [dict(self.t, gp='5')],
                  [dict(self.t, potential_ast='NaN')], [dict(self.t, potential_ast='2.5')], [dict(self.t, player_name=None)]):
            with self.subTest(t=t):
                r = self.run_audit(t=t)
                self.assertEqual(r['status'], 'BLOCKED')
                self.assertEqual(r['rows'], [])

    def test_ambiguous_box_fails_closed(self):
        r = self.run_audit(b=[self.b, dict(self.b, player_id='other')])
        self.assertEqual(r['status'], 'BLOCKED')
        self.assertEqual(r['rows'], [])

    def test_incomplete_coverage_fails_closed(self):
        r = self.run_audit(b=[self.b, dict(self.b, player_id='other', player_name='Second Player')])
        self.assertEqual(r['status'], 'BLOCKED')
        self.assertEqual(r['rows'], [])

    def test_dnp_not_required(self):
        r = self.run_audit(b=[self.b, dict(self.b, player_id='other', player_name='Inactive', did_not_play='True')])
        self.assertEqual(r['status'], 'VALIDATED')


if __name__ == '__main__':
    unittest.main()
