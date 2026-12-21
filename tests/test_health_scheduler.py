from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import make_server
import health_scheduler
import site_dashboard
import site_health
from storage import Conflict

URL = 'https://example.org/guide'
REPORT = dict(requested=URL, url=URL, http=404, headers_ms=20, findings=[], error='HTTP 404')


class HealthSchedulerTests(TestCase):
    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())
        self.server = self.enterContext(make_server(self.directory))
        self.store = self.server.store
        self.project = self.store.list()[0]['id']
        self.input = dict(id=self.project, url=URL, enabled=True, interval_minutes=15, revision=0)

    def test_first_check_writes_shared_history_and_next_run_survives_restart(self):
        initial = health_scheduler.configure(self.store, self.input, now=100)
        self.assertEqual(initial['next_at'], 100)
        with patch('site_health.capture', return_value=REPORT) as network:
            with patch('health_scheduler.time', side_effect=[100, 103, 104]):
                self.assertTrue(health_scheduler.run_due(self.store))
                self.assertFalse(health_scheduler.run_due(self.store))
            network.assert_called_once_with(URL)
        with make_server(self.directory) as reopened, reopened.store.connect() as db:
            saved = health_scheduler.get(db, self.project, now=110)
            self.assertEqual((saved['last_checked'], saved['next_at']), (103, 1003))
            report, = site_health.history(db, self.project)
            self.assertEqual((report['source'], report['http']), ('scheduled', 404))
            dashboard = site_dashboard.report(db, self.store.assets, {'project': self.project})
            self.assertEqual(dashboard['schedules'][0]['next_at'], 1003)
            self.assertEqual(dashboard['health']['errors'], 1)

    def test_lease_prevents_a_second_claim_and_recovers_after_expiry(self):
        health_scheduler.configure(self.store, self.input, now=100)
        first = health_scheduler.claim(self.store, 100)
        self.assertIsNone(health_scheduler.claim(self.store, 101))
        recovered = health_scheduler.claim(self.store, 100 + health_scheduler.LEASE_SECONDS)
        self.assertNotEqual(first['lease'], recovered['lease'])
        self.assertIsNone(health_scheduler.complete(self.store, first, REPORT, 401))
        self.assertIsNotNone(health_scheduler.complete(self.store, recovered, REPORT, 402))
        with self.store.connect() as db:
            self.assertEqual(len(site_health.history(db, self.project)), 1)

    def test_pause_stops_future_checks_and_ignores_result_from_older_settings(self):
        saved = health_scheduler.configure(self.store, self.input, now=100)
        running = health_scheduler.claim(self.store, 100)
        with self.assertRaises(Conflict):
            health_scheduler.configure(self.store, dict(self.input, enabled=False), now=101)
        paused = health_scheduler.configure(self.store, dict(self.input, revision=saved['revision'],
            enabled=False, url=''), now=102)
        self.assertFalse(paused['enabled'])
        self.assertIsNone(paused['next_at'])
        self.assertIsNone(health_scheduler.complete(self.store, running, REPORT, 103))
        self.assertIsNone(health_scheduler.claim(self.store, 5000))
        with self.store.connect() as db:
            self.assertEqual(site_health.history(db, self.project), [])
            dashboard = site_dashboard.report(db, self.store.assets, {'project': self.project})
            self.assertEqual(dashboard['schedules'], [])

    def test_repeated_identical_save_does_not_reset_cadence(self):
        saved = health_scheduler.configure(self.store, self.input, now=100)
        running = health_scheduler.claim(self.store, 100)
        health_scheduler.complete(self.store, running, REPORT, 104)
        again = health_scheduler.configure(self.store, dict(self.input, revision=saved['revision']), now=200)
        self.assertEqual(again['revision'], saved['revision'])
        self.assertEqual(again['next_at'], 1004)

    def test_rejects_non_public_or_non_standard_addresses_without_network(self):
        with patch('site_health.capture') as network:
            for url in ('http://localhost/', 'http://127.0.0.1/', 'https://example.org:8443/',
                        'http://[::1]/', 'https://example.org/#part'):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    health_scheduler.configure(self.store, dict(self.input, url=url), now=100)
            network.assert_not_called()
        with self.store.connect() as db:
            self.assertIsNone(health_scheduler.get(db, self.project))
