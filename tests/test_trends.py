from datetime import date, timedelta
from unittest import TestCase

from research import read_csv
from trends import PERIODS, compare, period_report, scenarios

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
        self.assertEqual(scenarios(5000, [1.3, 3, 8], 50), [32, 75, 200])
        with self.assertRaises(ValueError):
            scenarios(100, [0, 1, 2], 120)
        for values in ([10, 1, 2], [0, float('nan'), 25], [0, False, 25]):
            with self.assertRaises(ValueError):
                scenarios(100, values)


    def test_interest_periods_keep_scales_and_volume_separate(self):
        base = dict(query='Test', country='BR', language='pt', engine='google',
                    source='planner', region='', city='', device='', interest_scale='Series A')
        rows = [dict(base, date='2026-10-07', volume=800, interest=20),
                dict(base, date='2026-10-14', volume=600, interest=50),
                dict(base, date='2026-10-07', volume=None, interest=90, interest_scale='Series B')]
        for span in PERIODS:
            end = date(2026, 10, 14)
            shifted = [dict(rows[0], date=str(end - timedelta(days=span))), *rows[1:]]
            result = period_report(shifted, {'period': span, 'metric': 'interest'})
            self.assertEqual(result['total'], 1)
            self.assertEqual(result['items'][0]['delta'], 30)
            self.assertEqual(result['items'][0]['direction'], 'up')
            self.assertEqual(result['items'][0]['scale'], 'Series A')
        result = period_report(rows, {'period': 7})
        self.assertEqual(result['items'][0]['delta'], -200)
        self.assertEqual(result['items'][0]['direction'], 'down')

    def test_recurring_peaks_temporary_spikes_and_related_context(self):
        base = dict(query='Website', country='BR', language='en', engine='google',
                    source='planner', region='', city='', device='')
        monthly = [dict(base, date=f'{year}-{month:02d}-10', volume=100 if month == 10 else 30)
                   for year in (2024, 2025) for month in range(1, 13)]
        points = [dict(base, date=f'2026-10-{day:02d}', volume=volume)
                  for day, volume in [(5, 30), (8, 40), (10, 120), (12, 35), (14, 40)]]
        related = [dict(base, query='Guide', date='2026-10-03', relation='related', seed_query='website'),
                   dict(base, query='New guide', date='2026-10-13', relation='related', seed_query='Website'),
                   dict(base, query='Separate source', date='2026-10-14', relation='related', seed_query='Website',
                        source='another')]
        report = period_report(monthly + points + related, {'period': 7})
        item, = report['items']
        self.assertEqual(item['peak_months'], [10])
        self.assertEqual(item['spike']['date'], '2026-10-10')
        self.assertEqual(item['recent_count'], 4)
        self.assertEqual([row['query'] for row in report['related']], ['New guide'])

    def test_relative_interest_requires_a_scale(self):
        header = 'country,language,engine,query,source,date,interest,interest_scale'
        payload = f'{header}\nBR,pt,google,Query,Import,2026-10-14,60,'
        with self.assertRaisesRegex(ValueError, 'interest_scale'):
            read_csv(payload.encode())
        self.assertEqual(read_csv((payload + 'br-oct').encode())[0]['interest'], 60)
