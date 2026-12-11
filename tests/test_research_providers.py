from unittest import TestCase
from unittest.mock import patch

from analytics import ProviderError
from research import FACTORS, select_rows
from research_providers import load

TOKEN = 'test_token_used_for_request_only'
GOOGLE = {'name': 'Site data', 'provider': 'google', 'target': 'sc-domain:example.org',
          'token': TOKEN, 'start': '2026-10-01', 'end': '2026-10-08', 'language': 'pt-BR',
          'query': 'garden', 'country': 'BR,MX', 'device': 'mobile'}
YANDEX = dict(GOOGLE, provider='yandex', target='https:example.org:443', region_id=1, language='ru')


class ResearchProvidersTests(TestCase):
    def test_google_sends_one_filtered_request_and_does_not_infer_market_demand(self):
        response = {'rows': [
            {'keys': ['garden', 'bra', 'MOBILE'], 'clicks': 8, 'impressions': 120, 'ctr': 0.066, 'position': 8.4},
            {'keys': ['garden kit', 'mex', 'MOBILE'], 'clicks': 0, 'impressions': 10, 'ctr': 0, 'position': 8},
            {'keys': ['garden', 'zzz', 'MOBILE'], 'impressions': 100},
            {'keys': ['garden', 'bra', 'TABLET'], 'impressions': 120},
        ]}
        with patch('analytics.request', return_value=response) as request:
            name, rows, source = load(GOOGLE)
        provider, path, key, body = request.call_args.args
        self.assertEqual((provider, key), ('google', TOKEN))
        self.assertTrue(path.endswith('/sc-domain%3Aexample.org/searchAnalytics/query'))
        self.assertEqual(body['dimensions'], ['query', 'country', 'device'])
        self.assertEqual(body['dimensionFilterGroups'], [{
            'groupType': 'and',
            'filters': [{'dimension': 'query', 'operator': 'contains', 'expression': 'garden'},
                        {'dimension': 'device', 'operator': 'equals', 'expression': 'MOBILE'}],
            'filterLists': [{'dimension': 'country', 'expressions': ['BRA', 'MEX']}],
        }])
        self.assertEqual(name, 'Site data')
        self.assertEqual([row['country'] for row in rows], ['BR', 'MX'])
        self.assertEqual(rows[0]['site_impressions'], 120)
        self.assertAlmostEqual(rows[0]['site_ctr'], 6.6)
        self.assertEqual(rows[0]['period_start'], '2026-10-01')
        self.assertEqual(rows[0]['date'], '2026-10-08')
        self.assertEqual(rows[1]['site_clicks'], 0)
        self.assertTrue(all(row['volume'] is None for row in rows))
        self.assertTrue(all(row['coverage'] == 0 for row in select_rows(rows, {}, dict.fromkeys(FACTORS, 1))))
        self.assertNotIn(TOKEN, str(source))

    def test_yandex_keeps_daily_demand_and_site_statistics_separate(self):
        observations = {'count': 600, 'text_indicator_to_statistics': [{
            'text_indicator': {'type': 'QUERY', 'value': 'garden'},
            'statistics': [
                {'date': '2026-10-08', 'field': 'DEMAND', 'value': 40.0},
                {'date': '2026-10-08', 'field': 'CLICKS', 'value': 1.0},
                {'date': '2026-10-08', 'field': 'IMPRESSIONS', 'value': 52.0},
                {'date': '2026-10-08', 'field': 'CTR', 'value': 1.92},
                {'date': '2026-10-06', 'field': 'IMPRESSIONS', 'value': 8.0},
                {'date': '2026-09-30', 'field': 'DEMAND', 'value': 60.0}
            ],
        }]}
        with patch('analytics.request', side_effect=[{'user_id': 51}, observations]) as request:
            _, rows, source = load(YANDEX)
        self.assertEqual(request.call_args_list[0].args, ('yandex', '/v4/user', TOKEN))
        provider, path, key, body = request.call_args_list[1].args
        self.assertEqual((provider, key), ('yandex', TOKEN))
        self.assertEqual(path, '/v4/user/51/hosts/https%3Aexample.org%3A443/query-analytics/list')
        self.assertEqual(body['region_ids'], [1])
        self.assertEqual(body['search_location'], 'WEB_LOCATION')
        self.assertEqual(body['filters']['text_filters'][0]['operation'], 'TEXT_CONTAINS')
        self.assertTrue(source['limited'])
        self.assertEqual(source['region'], 'Москва и Московская область')
        self.assertEqual([row['date'] for row in rows], ['2026-10-08', '2026-10-06'])
        self.assertEqual((rows[0]['country'], rows[0]['volume'], rows[0]['site_impressions']), ('RU', 40, 52))
        self.assertEqual(rows[0]['site_ctr'], 1.92)
        self.assertIsNone(rows[1]['volume'])
        self.assertEqual(rows[1]['site_impressions'], 8)
        self.assertNotIn(TOKEN, str(source))

    def test_invalid_parameters_do_not_contact_a_provider(self):
        for data in (dict(GOOGLE, country='AA'), dict(GOOGLE, target='https://example.org/?credential=123'),
                     dict(YANDEX, region_id=0), dict(GOOGLE, language=''), dict(GOOGLE, token='')):
            with self.subTest(data=data), patch('analytics.request') as request:
                with self.assertRaises(ValueError):
                    load(data)
                request.assert_not_called()

    def test_conflicting_rows_are_rejected_instead_of_double_counted(self):
        keys = ['garden', 'bra', 'MOBILE']
        response = {'rows': [{'keys': keys, 'impressions': 100}, {'keys': keys, 'impressions': 120}]}
        with patch('analytics.request', return_value=response), self.assertRaises(ProviderError):
            load(GOOGLE)
