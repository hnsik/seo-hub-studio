from tempfile import TemporaryDirectory
from unittest import TestCase

import analytics
from app import make_server
import finance
import site_center
import site_dashboard

DAILY = dict(provider='google', target='sc-domain:example.org', dimension='date',
             start='2026-10-08', end='2026-10-14', fetched='2026-10-15T10:00:00+00:00',
             rows=[dict(key='2026-10-08', clicks=4, impressions=10, position=4),
                   dict(key='2026-10-14', clicks=6, impressions=20, position=7)])


class DashboardTests(TestCase):
    def test_daily_reports_are_kept_independently_and_aggregate_observations(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as app, app.store.connect() as db:
            first, second, *_ = app.store.list()
            analytics.save_report(db, first['id'], DAILY)
            analytics.save_report(db, first['id'], dict(DAILY, dimension='query', rows=[]))
            analytics.save_report(db, second['id'], dict(DAILY, target='sc-domain:other.org', rows=[
                dict(key='2026-10-14', clicks=100, impressions=200, position=1),
            ]))
            for currency, amount in [('USD', '20'), ('EUR', '10')]:
                finance.record(db, first['id'], {'day': '2026-10-14', 'currency': currency,
                    'kind': 'cost', 'category': 'hosting', 'amount': amount})
            data = site_dashboard.report(db, app.store.assets, {
                'period': 7, 'end': '2026-10-14', 'project': first['id'],
            })
            self.assertEqual((data['start'], data['end']), ('2026-10-08', '2026-10-14'))
            self.assertEqual(len(data['sources']), 1)
            self.assertEqual(len(data['series']['rows']), 2)
            self.assertEqual(data['series']['summary']['clicks'], 10)
            self.assertEqual(data['series']['summary']['position'], 6)
            self.assertAlmostEqual(data['series']['summary']['ctr'], 100 / 3)
            self.assertEqual([(row['currency'], row['costs']) for row in data['finance']],
                             [('EUR', 1000), ('USD', 2000)])
            self.assertEqual(analytics.saved_reports(db, first['id'])[0]['dimension'], 'query')
            center = site_center.listing(db, app.store.assets, {'project': first['id']})
            self.assertEqual(center['projects'][0]['search']['clicks'], 10)

    def test_legacy_daily_report_migrates_and_conflicting_dates_do_not_override(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as app, app.store.connect() as db:
            ident = app.store.list()[0]['id']
            analytics.save_report(db, ident, DAILY)
            db.execute('DROP TABLE analytics_daily')
        with make_server(root) as app, app.store.connect() as db:
            analytics.save_report(db, ident, dict(DAILY, fetched='2026-10-16T10:00:00+00:00',
                rows=[dict(DAILY['rows'][0], clicks=70), dict(DAILY['rows'][0], clicks=72)]))
            data = site_dashboard.report(db, app.store.assets, {'period': 14, 'end': '2026-10-14'})
            self.assertEqual(data['series']['summary']['clicks'], 10)
            self.assertEqual(data['series']['summary']['impressions'], 30)
