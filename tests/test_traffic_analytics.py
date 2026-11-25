from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import analytics
import traffic_analytics


def ga4_report(sessions, clicks):
    def point(day, value):
        return {'dimensionValues': [{'value': day}], 'metricValues': [{'value': str(value)}]}

    return {'reports': [
        {'rows': [point('20261014', sessions), point('20261010', 0)]},
        {'rows': [point('20261014', clicks), point('20261012', 4)]},
    ]}


class TrafficAnalyticsTests(TestCase):
    options = dict(provider='ga4', target='1234', token='sample-token', start='2026-10-08', end='2026-10-14')

    def test_ga4_queries_organic_sessions_and_outbound_events(self):
        with patch('analytics.request', return_value=ga4_report(24, 8)) as network:
            report = traffic_analytics.load(self.options)
        provider, path, token, body = network.call_args.args
        self.assertEqual((provider, path, token), ('ga4', '/v1beta/properties/1234:batchRunReports', 'sample-token'))
        session, outbound = body['requests']
        self.assertEqual(session['dateRanges'], [{'startDate': '2026-10-08', 'endDate': '2026-10-14'}])
        self.assertEqual(session['dimensions'], [{'name': 'date'}])
        self.assertEqual(session['metrics'], [{'name': 'sessions'}])
        self.assertEqual(session['dimensionFilter']['filter']['fieldName'], 'sessionDefaultChannelGroup')
        self.assertEqual(session['dimensionFilter']['filter']['stringFilter']['value'], 'Organic Search')
        self.assertEqual(outbound['metrics'], [{'name': 'eventCount'}])
        self.assertEqual([(item['filter']['fieldName'], item['filter']['stringFilter']['value'])
                          for item in outbound['dimensionFilter']['andGroup']['expressions']],
                         [('eventName', 'click'), ('outbound', 'true')])
        self.assertEqual(report['rows'], [
            dict(key='2026-10-10', organic_sessions=0, outbound_clicks=None),
            dict(key='2026-10-12', organic_sessions=None, outbound_clicks=4),
            dict(key='2026-10-14', organic_sessions=24, outbound_clicks=8),
        ])
        self.assertNotIn('token', report)
        self.assertIn(b'2026-10-14,24,8', traffic_analytics.export_csv(report))

    def test_metrica_reads_organic_visits_by_day(self):
        data = {'data': [{'dimensions': [{'name': '2026-10-14'}], 'metrics': [11.0]}],
                'sampled': False, 'total_rows': 1}
        with patch('analytics.request', return_value=data) as network:
            report = traffic_analytics.load(dict(self.options, provider='metrica'))
        provider, path, _ = network.call_args.args
        self.assertEqual(provider, 'metrica')
        url = urlsplit(path)
        self.assertEqual(url.path, '/stat/v1/data')
        self.assertEqual(parse_qs(url.query), {'ids': ['1234'], 'date1': ['2026-10-08'], 'date2': ['2026-10-14'],
            'dimensions': ['ym:s:date'], 'metrics': ['ym:s:visits'], 'filters': ["ym:s:lastTrafficSource=='organic'"],
            'accuracy': ['full'], 'limit': ['366']})
        self.assertEqual(report['rows'], [dict(key='2026-10-14', organic_sessions=11, outbound_clicks=None)])
        self.assertNotIn(b'outbound_clicks', traffic_analytics.export_csv(report))

    def test_sampled_and_truncated_reports_are_rejected(self):
        truncated = ga4_report(24, 8)
        truncated['reports'][1]['rowCount'] = 3
        for provider, response in [('ga4', truncated), ('metrica', {'data': [], 'sampled': True})]:
            with self.subTest(provider=provider), patch('analytics.request', return_value=response):
                with self.assertRaises(analytics.ProviderError) as error:
                    traffic_analytics.load(dict(self.options, provider=provider))
                self.assertEqual(error.exception.code, 'partial_data')

    def test_invalid_property_does_not_trigger_a_request(self):
        with patch('analytics.request') as network, self.assertRaises(ValueError):
            traffic_analytics.load(dict(self.options, target='1234:report'))
        network.assert_not_called()
