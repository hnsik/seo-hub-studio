from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import make_server
import analytics
from presets import block, project
from storage import Conflict
import traffic_segments as segments


def ga_row(keys, *values):
    return dict(dimensionValues=[dict(value=value) for value in keys],
                metricValues=[dict(value=str(value)) for value in values])


class SegmentTests(TestCase):
    options = dict(provider='ga4', target='1234', token='sample-token', start='2026-10-08', end='2026-10-14')

    def test_ga4_splits_dimensions_and_preserves_unknown_metric(self):
        for group, keys in [('country', ['Canada']), ('source', ['guide', 'referral']),
                            ('device', ['mobile']), ('campaign', ['guide', 'referral', 'winter'])]:
            reports = [dict(rows=[ga_row(keys, 12, 35)]), dict(rows=[ga_row(keys, 0)]), dict(rows=[])]
            with self.subTest(group=group), patch('analytics.request', return_value=dict(reports=reports)) as network:
                report = segments.load(dict(self.options, group=group))
                provider, path, token, body = network.call_args.args
                self.assertEqual((provider, path, token),
                                 ('ga4', '/v1beta/properties/1234:batchRunReports', 'sample-token'))
                general, organic, outbound = body['requests']
                self.assertEqual(general['dimensions'], [dict(name=k) for k in segments.GROUPS[group]])
                self.assertEqual(general['metrics'], [dict(name='sessions'), dict(name='screenPageViews')])
                self.assertNotIn('dimensionFilter', general)
                self.assertEqual(organic['dimensionFilter']['filter']['stringFilter']['value'], 'Organic Search')
                self.assertEqual(outbound['metrics'], [dict(name='eventCount')])
                self.assertEqual(report['totals'], dict(sessions=12, views=35, organic_sessions=0, outbound_clicks=None))
                self.assertEqual([report['rows'][0][key] for key in segments.GROUPS[group]], keys)
                self.assertNotIn('sample-token', str(report))

    def test_clicks_group_by_all_five_tags_discard_address_query_and_fragment(self):
        one = 'https://out.example/path?utm_source=ABC&utm_content=link&utm_campaign=Snow+day&private=secret#login'
        two = 'https://other.example/?utm_campaign=Snow%20day&UTM_SOURCE=ABC&utm_content=link'
        rows = [ga_row([one], 4), ga_row([two], 3), ga_row([two + '&utm_term=boat'], 2),
                ga_row(['https://out.example/path'], 1)]
        with patch('analytics.request', return_value=dict(reports=[dict(rows=rows)])) as network:
            data = segments.load(dict(self.options, group='outbound'))
        request, = network.call_args.args[3]['requests']
        self.assertEqual(request['dimensions'], [dict(name='linkUrl')])
        self.assertEqual([x['filter']['fieldName'] for x in request['dimensionFilter']['andGroup']['expressions']],
                         ['eventName', 'outbound'])
        self.assertEqual(data['totals'], dict(outbound_clicks=10))
        self.assertEqual([row['outbound_clicks'] for row in data['rows']], [7, 2, 1])
        for secret in ('example', 'private', 'secret', 'login', 'sample-token'):
            self.assertNotIn(secret, str(data))
        site = project('Site', '', '#112233', '#223344', [
            block('hero', 'Home', button='Go', url=one),
            block('links', 'List', 'Other|' + two + '\nBad|' + one.replace('#login', '&utm_source=other')
                  + '\nUnmatched|https://out.example/?utm_medium=other')])
        compared = segments.compare(data, dict(site, revision=4))
        self.assertEqual([row['links'] for row in compared['rows']], [2, 0, None])
        self.assertEqual(compared['rows'][0]['pages'], ['index.html'])
        self.assertEqual((compared['unmatched'], compared['skipped'], compared['revision']), (1, 1, 4))
        self.assertNotIn('links', data['rows'][0])

    def test_invalid_and_partial_provider_data(self):
        valid = dict(rows=[ga_row(['mobile'], 4, 10)])
        invalid = [dict(valid, rowCount=2), dict(valid, metadata={'samplingMetadatas': [{}]}),
                   dict(valid, metadata={'subjectToThresholding': True}),
                   dict(valid, metadata={'schemaRestrictionResponse': {'activeMetricRestrictions': [{}]}}),
                   dict(valid, dimensionHeaders=[dict(name='country')]),
                   dict(valid, metricHeaders=[dict(name='screenPageViews'), dict(name='sessions')]),
                   dict(rows=[ga_row(['mobile'], 1)]), dict(rows=[ga_row(['mobile'], -1, 5)]),
                   dict(rows=valid['rows'] * 2), dict(rows=[ga_row(['user@example.com'], 1, 2)])]
        for report in invalid:
            with self.subTest(report=report), patch('analytics.request', return_value=dict(reports=[report, {}, {}])):
                with self.assertRaises(analytics.ProviderError):
                    segments.load(dict(self.options, group='device'))
        with patch('analytics.request') as network:
            for changes in (dict(target='not-id', group='source'), dict(group='linkUrl'), dict(group=[]),
                            dict(provider='bad', group='source'), dict(group='source', start='2021-01-01')):
                with self.assertRaises(ValueError):
                    segments.load({**self.options, **changes})
            network.assert_not_called()

    def test_csv_examples_validation_and_formula_defense(self):
        with patch('analytics.request') as network:
            for group in segments.GROUPS:
                content = segments.csv_data(group).decode()
                result = segments.load(dict(self.options, provider='csv', content=content, group=group))
                self.assertEqual(len(result['rows']), 1)
                self.assertNotIn(self.options['token'], str(result))
            network.assert_not_called()
        head = 'country,sessions,organic_sessions,views,outbound_clicks\n'
        options = dict(self.options, provider='csv', group='country')
        for data in ['bad,header', head, head + 'X,1,2,4,5', head + 'X,1.0,0,4,5',
                     head + 'X,,,,', head + 'X,0,0,0,0\nX,1,0,2,3', head + 'https://a.example,1,1,1,1',
                     head + 'X,9007199254740992,0,2,0', head + 'X,2,0,0,1,extra',
                     head + ''.join(f'Row {n},1,0,3,1\n' for n in range(251)), 'x' * 524289]:
            with self.subTest(length=len(data)), self.assertRaises(ValueError):
                segments.load(dict(options, content=data))
        result = segments.load(dict(options, content=head + '=1+1,1,0,4,\nOther,0,,,2'))
        self.assertEqual(result['totals'], dict(sessions=1, organic_sessions=None, views=None, outbound_clicks=None))
        self.assertIn(b"'=1+1,1,0,4,", segments.csv_data('country', result))

    def test_separate_history_restart_revision_check_and_removal(self):
        options = dict(self.options, provider='csv', group='outbound', content=segments.csv_data('outbound').decode())
        with TemporaryDirectory() as root:
            with make_server(root) as server:
                store = server.store
                first, second = [store.get(s['id']) for s in store.list()[:2]]
                data = segments.load(options)
                segments.save(store, first, data)
                other = segments.save(store, second, segments.load(options))
                for _ in range(30):
                    last = segments.save(store, first, segments.load(options))
                store.save(first['id'], dict(first, title='New'), first['revision'])
                with self.assertRaises(Conflict):
                    segments.save(store, first, segments.load(options))
            with make_server(root) as server, server.store.connect() as db:
                current = server.store.get(first['id'])
                reports = segments.history(db, first['id'])
                self.assertEqual(len(reports), 30)
                self.assertEqual(reports[0]['id'], last['id'])
                self.assertEqual(segments.saved(db, current, last['id'])['revision'], current['revision'])
                self.assertEqual(segments.history(db, second['id'])[0]['id'], other['id'])
                for key in (data['id'], other['id']):
                    with self.assertRaises(KeyError):
                        segments.saved(db, first, key)
                with self.assertRaises(ValueError):
                    segments.remove(db, first['id'], last['id'], 1)
                segments.remove(db, first['id'], last['id'], True)
                self.assertEqual(len(segments.history(db, first['id'])), 29)
                self.assertFalse(analytics.saved_reports(db, first['id']))
