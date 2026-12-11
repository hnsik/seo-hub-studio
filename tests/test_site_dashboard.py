from datetime import UTC, datetime, timedelta
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

import analytics
from app import make_server
import domain_expiration
import finance
import site_center
import site_dashboard
import site_health
import traffic_analytics

DAILY = dict(provider='google', target='sc-domain:example.org', dimension='date',
             start='2026-10-08', end='2026-10-14', fetched='2026-10-15T10:00:00+00:00',
             rows=[dict(key='2026-10-08', clicks=4, impressions=10, position=4),
                   dict(key='2026-10-14', clicks=6, impressions=20, position=7)])


class DashboardTests(TestCase):
    def test_dashboard_scopes_upcoming_registrations_and_confirmed_publication_tasks(self):
        root = self.enterContext(TemporaryDirectory())
        clock = datetime.now(UTC)
        with make_server(root) as app, app.store.connect() as db:
            first, second, *_ = app.store.list()
            for project, domain, days in [(first, 'near.example', 10), (first, 'later.example', 90),
                                          (second, 'other.example', 5)]:
                domain_expiration.save(db, project['id'], dict(domain=domain, status='verified',
                    checked=clock.isoformat(), expiration=(clock + timedelta(days=days)).isoformat(),
                    source='https://rdap.example.org/'))
        with make_server(root) as app:
            project = app.store.get(first['id'])
            scheduler = app.scheduled_publisher
            raw = dict(id=project['id'], revision=project['revision'], provider='vercel',
                       target='prj_test', due=int(clock.timestamp()) + 600)
            accepted = scheduler.plan(raw)
            scheduler.confirm(dict(id=project['id'], schedule=accepted['id'], confirmed=True, token='sample-token-only'))
            scheduler.plan(dict(raw, target='prj_unconfirmed'))
            with app.store.connect() as db:
                dashboard = site_dashboard.report(db, app.store.assets, {'project': first['id']})
                self.assertEqual([row['domain'] for row in dashboard['registrations']], ['near.example'])
                scheduled, = dashboard['publications']
                self.assertEqual((scheduled['target'], scheduled['state']), ('prj_test', 'waiting'))
                self.assertNotIn('credential', scheduled)
                scheduler.cancel(dict(id=project['id'], schedule=accepted['id']))
                self.assertEqual(site_dashboard.report(db, app.store.assets,
                    {'project': first['id']})['publications'], [])

    def test_update_with_sparse_traffic_metrics_preserves_other_observations(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as app, app.store.connect() as db:
            ident = app.store.list()[0]['id']
            report = dict(provider='ga4', target='1234', dimension='date', start='2026-10-14', end='2026-10-14')
            for date, organic, outbound in [('15', 24, 4), ('16', 0, None), ('15', 44, 5)]:
                traffic_analytics.save_report(db, ident, dict(report, fetched=f'2026-10-{date}T12:00:00+00:00',
                    rows=[dict(key='2026-10-14', organic_sessions=organic, outbound_clicks=outbound)]))
            traffic = site_dashboard.report(db, app.store.assets, {'project': ident, 'end': '2026-10-14'})['traffic']
            self.assertEqual(traffic['summary'], {'organic_sessions': 0, 'outbound_clicks': 5})

    def test_dashboard_counts_latest_health_check_per_url_for_selected_projects(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as app, app.store.connect() as db:
            first, second, *_ = app.store.list()
            options = dict(project=first['id'], end='2026-10-14')
            self.assertIsNone(site_dashboard.report(db, app.store.assets, options)['health'])
            repaired = 'https://example.org/repaired'
            recorded = datetime(2026, 10, 14, 12, tzinfo=UTC)
            with patch('site_health.datetime') as clock, patch('site_health.uuid4', side_effect=[UUID(int=8), UUID(int=7)]):
                clock.now.return_value = recorded
                site_health.save(db, first['id'], dict(requested=repaired, http=404))
                site_health.save(db, first['id'], dict(requested=repaired, http=200, findings=['Missing title']))
            site_health.save(db, first['id'], dict(requested='https://example.org/offline', error='Connection timeout'))
            site_health.save(db, second['id'], dict(requested='https://other.org/not-found', http=404))
            report = site_dashboard.report(db, app.store.assets, options)
            self.assertEqual(report['health'], dict(checked=2, errors=1))
            repaired_checks = [row for row in site_health.history(db, first['id']) if row['requested'] == repaired]
            self.assertEqual([row['http'] for row in repaired_checks], [200, 404])

    def test_newer_connection_attempt_cannot_be_overwritten_by_slower_requests(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as app, app.store.connect() as db:
            ident = app.store.list()[0]['id']
            first = datetime(2026, 10, 14, 12, tzinfo=UTC)
            second = first + timedelta(seconds=1)
            analytics.record_connection(db, ident, 'ga4', '1234', second.isoformat(), 'ok')
            analytics.record_connection(db, ident, 'ga4', '2345', first.isoformat(), 'authorization')
            connections = site_dashboard.report(db, app.store.assets, {'project': ident})['connections']
            self.assertEqual([(entry['target'], entry['status']) for entry in connections], [('1234', 'ok')])

    def test_google_history_migrates_and_yandex_devices_stay_separate(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as app, app.store.connect() as db:
            ident = app.store.list()[0]['id']
            db.execute('DROP TABLE analytics_daily')
            db.execute('''CREATE TABLE analytics_daily(
                project_id TEXT NOT NULL, target TEXT NOT NULL, day TEXT NOT NULL, captured TEXT NOT NULL,
                clicks REAL, impressions REAL, position REAL, PRIMARY KEY(project_id,target,day))''')
            db.execute('INSERT INTO analytics_daily VALUES (?,?,?,?,?,?,?)',
                       (ident, DAILY['target'], '2026-10-14', DAILY['fetched'], 12, 24, 5))
            analytics.save_report(db, ident, dict(DAILY, dimension='query', rows=[]))
        with make_server(root) as app, app.store.connect() as db:
            host = 'https:example.org:443'
            for device, clicks in [('ALL', 20), ('MOBILE', 8)]:
                analytics.save_report(db, ident, dict(DAILY, provider='yandex', target=host, device=device,
                    fetched='2026-10-16T12:00:00+00:00', rows=[dict(DAILY['rows'][1], clicks=clicks)]))
            analytics.save_report(db, ident, dict(DAILY, provider='yandex', target=host, dimension='query', rows=[]))
        with make_server(root) as app, app.store.connect() as db:
            self.assertEqual(analytics.latest_daily(db, ident)['rows'][0]['clicks'], 12)
            options = dict(project=ident, period=7, end='2026-10-14', series_project=ident,
                           series_target=host, series_provider='yandex', series_device='MOBILE')
            dashboard = site_dashboard.report(db, app.store.assets, options)
            self.assertEqual(len(dashboard['sources']), 3)
            self.assertEqual(dashboard['series']['summary']['clicks'], 8)
            yandex = site_dashboard.report(db, app.store.assets, dict(options, search_provider='yandex'))
            self.assertEqual([row['device'] for row in yandex['sources']], ['ALL', 'MOBILE'])
            google = site_dashboard.report(db, app.store.assets, dict(options, search_provider='google'))
            self.assertEqual(google['series']['summary']['clicks'], 12)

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
