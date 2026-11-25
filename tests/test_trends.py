from unittest import TestCase

from trends import compare, scenarios

class TrendsTests(TestCase):
    def test_comparison_separates_sources_and_drops_ambiguous_dates(self):
        base = dict(query='Test', country='BR', language='pt', engine='google',
                    source='planner', region='', city='', device='')
        rows = [dict(base, date='2025-01-01', volume=100),
                dict(base, date='2025-02-01', volume=130),
                dict(base, source='other', date='2025-02-01', volume=500)]
        result, = compare(rows)['items']
        self.assertEqual((result['delta'], result['percent']), (30, 30))
        self.assertEqual(compare(rows + [dict(base, date='2025-02-01', volume=140)])['total'], 0)

    def test_click_scenarios_use_explicit_assumptions(self):
        self.assertEqual(scenarios(5000, [1.3, 3, 8]), [65, 150, 400])
        for values in ([10, 1, 2], [0, float('nan'), 25], [0, False, 25]):
            with self.assertRaises(ValueError):
                scenarios(100, values)
