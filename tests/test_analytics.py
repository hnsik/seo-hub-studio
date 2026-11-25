from datetime import date
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from analytics import export_csv, google, load, yandex

class AnalyticsTests(TestCase):
    def test_yandex_history_joins_sparse_indicators_by_local_day(self):
        def point(day, value):
            return {'date': day + 'T00:00:00.000+03:00', 'value': value}

        with patch('analytics.request', side_effect=[{'user_id': 42}, {'indicators': {
            'TOTAL_SHOWS': [point('2026-10-14', 20), point('2026-10-10', 10), point('2026-10-07', 30)],
            'TOTAL_CLICKS': [point('2026-10-14', 0), point('2026-10-10', 2), point('2026-10-10', 3)],
            'AVG_SHOW_POSITION': [point('2026-10-11', 2.5), point('2026-10-14', 6)],
        }}]) as network:
            report = load(dict(provider='yandex', target='https:example.org:443', token='sample-token',
                               start='2026-10-08', end='2026-10-14', dimension='date', device='MOBILE'))
        url = urlsplit(network.call_args.args[1])
        self.assertTrue(url.path.endswith('/search-queries/all/history'))
        self.assertEqual(parse_qs(url.query), {'device_type_indicator': ['MOBILE'],
            'query_indicator': ['TOTAL_CLICKS', 'TOTAL_SHOWS', 'AVG_SHOW_POSITION'],
            'date_from': ['2026-10-08T00:00:00+03:00'], 'date_to': ['2026-10-14T23:59:59+03:00']})
        self.assertEqual(report['device'], 'MOBILE')
        self.assertEqual(report['rows'], [
            dict(key='2026-10-10', clicks=None, impressions=10, ctr=None, position=None),
            dict(key='2026-10-11', clicks=None, impressions=None, ctr=None, position=2.5),
            dict(key='2026-10-14', clicks=0, impressions=20, ctr=0, position=6),
        ])
        self.assertIn(b'2026-10-14,0,20,0.0,6,MOBILE', export_csv(report))

    def test_google_property_url_is_encoded_and_metrics_are_normalized(self):
        with patch('analytics.request', return_value={'rows': [
            {'keys': ['search'], 'clicks': 2, 'impressions': 10, 'ctr': .2, 'position': 3.5}
        ]}) as api:
            rows, start, _ = google('https://example.com/folder/', 'testtoken', date(2026, 1, 1), date(2026, 1, 21), 'query')
        self.assertIn('https%3A%2F%2Fexample.com%2Ffolder%2F', api.call_args.args[1])
        self.assertEqual(start, '2026-01-01')
        self.assertEqual(rows[0], {'key': 'search', 'clicks': 2, 'impressions': 10, 'ctr': 20, 'position': 3.5})

    def test_yandex_returns_effective_dates_and_missing_metrics(self):
        with patch('analytics.request', side_effect=[{'user_id': 42}, {
            'date_from': '2026-01-03', 'date_to': '2026-01-05', 'queries': [
                {'query_text': 'текст', 'indicators': {'TOTAL_SHOWS': 20, 'TOTAL_CLICKS': 4}},
                {'query_text': 'второй', 'indicators': {}}
            ]
        }]) as api:
            rows, start, end = yandex('https:example.com:443', 'testtoken', date(2026, 1, 1), date(2026, 1, 6), 'ALL')
        self.assertIn('/v4/user/42/hosts/https%3Aexample.com%3A443/', api.call_args.args[1])
        self.assertEqual((start, end), ('2026-01-03', '2026-01-05'))
        self.assertEqual(rows[0]['ctr'], 20)
        self.assertIsNone(rows[1]['clicks'])

    def test_invalid_date_range_does_not_contact_provider(self):
        with patch('analytics.request') as network:
            with self.assertRaises(ValueError):
                load({'provider': 'google', 'token': 'sample-token', 'start': '2026-01-03', 'end': '2026-01-01'})
            network.assert_not_called()

    def test_csv_neutralizes_spreadsheet_formula(self):
        report = dict(provider='google', target='sc-domain:example.com', dimension='query', start='2026-01-01',
                      end='2026-01-02', rows=[dict(key='=1+1', clicks=0, impressions=0, ctr=None, position=None)])
        self.assertIn(b"'=1+1", export_csv(report))

class OverlapTests(TestCase):
    def test_groups_only_queries_with_multiple_pages_and_positive_impressions(self):
        data = dict(provider='google', target='sc-domain:example.org', token='sample-token',
                    start='2026-10-01', end='2026-10-03', dimension='query_page')
        rows = [{'keys': [query, 'https://example.org/' + key], 'impressions': impressions}
                for query, key, impressions in [('term', 'a', 9), ('term', 'b', 4), ('other', 'a', 7), ('other', 'c', 0)]]
        with patch('analytics.request', return_value={'rows': rows}) as call:
            report = load(data)
        self.assertEqual(call.call_args.args[3]['dimensions'], ['query', 'page'])
        self.assertEqual(report['overlaps'], [{'query': 'term', 'pages': 2, 'impressions': 13}])
        self.assertIn(b'key,page,clicks', export_csv(report))
