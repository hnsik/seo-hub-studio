from datetime import UTC, datetime, timedelta
from http.client import HTTPException
import json
import os
from tempfile import TemporaryDirectory
from time import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app import make_server
import domain_expiration
import finance
import indexing
import provider_errors
import rank_tracker
import research
import site_health
from storage import Conflict
import telegram_api
import telegram_events
import telegram_notifications
from test_rank_tracker import snapshots

TOKEN = '123456:' + 'fixture_token_credential_bytes'
CHAT = '-1002468101234'
PRIVATE_URL = 'https://example.org/secret-path?api_key=hidden'
DAY = '2026-11-27'


class NotificationTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = self.enterContext(make_server(directory))
        self.store = self.app.store
        self.project = self.store.list()[0]['id']
        self.now = int(time())
        self.notifier = telegram_notifications.Notifier(self.store, clock=lambda: self.now,
                                                        local_time=lambda now: datetime.fromtimestamp(now, UTC))

    def settings(self, **updates):
        values = dict(self.notifier.settings(), chat=CHAT, enabled=True, grouped=True, interval_minutes=5,
                      categories=list(telegram_events.CATEGORIES), token=TOKEN)
        return self.notifier.configure(values | updates)

    def report(self, *, http, tls=False):
        with self.store.connect() as db:
            site_health.save(db, self.project, dict(requested=PRIVATE_URL, http=http, tls_failed=tls,
                                                   error='provider contains ' + TOKEN if http != 200 else ''))

    def test_transitions_grouping_and_quiet_hours_without_private_payload(self):
        now = datetime.fromtimestamp(self.now, UTC).replace(hour=23, minute=59, second=0, microsecond=0)
        self.now = int(now.timestamp())
        self.report(http=200)
        saved = self.settings(quiet_start='22:00', quiet_end='07:00')
        self.assertNotIn(TOKEN, json.dumps(saved))
        self.report(http=503, tls=True)
        self.report(http=503, tls=True)
        self.report(http=200)
        self.report(http=503)
        with self.store.connect() as db:
            research.save_dataset(db, 'Confidential research title ' + TOKEN, [])
            indexing.save(db, self.project, dict(created='2026-11-27T00:00:00+00:00', url=PRIVATE_URL,
                                                 report={'verdict': 'FAIL'}))
            db.execute('INSERT INTO link_check_reports(project_id,body) VALUES (?,?)',
                       (self.project, json.dumps({'counts': {'broken': 2}, 'findings': [PRIVATE_URL]})))
        states = [item['category'] for item in self.notifier.history()]
        self.assertCountEqual(states, ['site', 'site', 'tls', 'links', 'research', 'index'])
        with patch('telegram_api.send_message', return_value=('sent', 0)) as send:
            self.assertFalse(self.notifier.run_due())
            self.now += 7 * 3600 + 60
            self.assertTrue(self.notifier.run_due())
            send.assert_called_once()
            credential, chat, message = send.call_args.args
            self.assertEqual((credential, chat), (TOKEN, CHAT))
            self.assertIn('Сайт недоступен × 2', message)
            for private in (PRIVATE_URL, TOKEN, 'Confidential research title', self.store.get(self.project)['name']):
                self.assertNotIn(private, message)
        self.assertTrue(all(row['state'] == 'sent' for row in self.notifier.history()))

    def test_retries_throttled_request_without_replaying_unknown_delivery(self):
        self.settings(grouped=False)
        with self.store.connect() as db:
            telegram_events.emit(db, 'dns', self.project, now=self.now)
            telegram_events.emit(db, 'index', self.project, now=self.now)
        with patch('telegram_api.send_message', side_effect=[('retry', 480), ('unknown', 0), ('sent', 0)]) as send:
            self.assertTrue(self.notifier.run_due())
            self.now += 479
            self.assertFalse(self.notifier.run_due())
            self.now += 1
            self.assertTrue(self.notifier.run_due())
            self.assertFalse(self.notifier.run_due())
            self.now += 300
            self.assertTrue(self.notifier.run_due())
            self.assertFalse(self.notifier.run_due())
        self.assertEqual(send.call_count, 3)
        self.assertEqual([(row['state'], row['attempts']) for row in self.notifier.history()],
                         [('sent', 1), ('unknown', 2)])

    def test_reopen_saved_settings_and_cancel_old_destination_queue(self):
        saved = self.settings()
        with self.store.connect() as db:
            telegram_events.emit(db, 'dns', self.project, now=self.now)
            db.execute('UPDATE telegram_queue SET state=\'sending\',lease=\'dead\',lease_until=?', (self.now - 1,))
        reopened = telegram_notifications.Notifier(self.store, clock=lambda: self.now)
        self.assertEqual(reopened.settings()['chat'], CHAT)
        self.assertEqual(reopened.settings()['token_ready'], os.name == 'nt')
        self.assertNotIn(TOKEN.encode(), self.store.database.read_bytes())
        with self.assertRaises(ValueError):
            self.notifier.configure(dict(saved, chat='-300'))
        switched = self.notifier.configure(dict(saved, chat='-300', token=TOKEN))
        self.assertEqual(self.notifier.history()[0]['state'], 'unknown')
        with self.assertRaises(Conflict):
            self.notifier.test(dict(confirmed=True, revision=saved['revision']))
        with self.store.connect() as db:
            telegram_events.emit(db, 'site', self.project, now=self.now)
        self.notifier.configure(dict(switched, enabled=False))
        self.assertEqual(self.notifier.history()[0]['state'], 'cancelled')
        with patch('telegram_api.send_message', return_value=('sent', 0)) as send:
            self.assertFalse(self.notifier.run_due())
            self.assertEqual(self.notifier.test(dict(confirmed=True, revision=switched['revision'] + 1)), {'state': 'sent'})
        send.assert_called_once_with(TOKEN, '-300', telegram_notifications.TEST_TEXT)

    def test_domain_thresholds_dns_positions_and_active_cloudflare(self):
        self.settings(categories=['domain', 'dns', 'rank', 'publish_ok', 'publish_error'])
        stamp = datetime.fromtimestamp(self.now, UTC)
        with self.store.connect() as db:
            domain_expiration.save(db, self.project, dict(status='registered', domain='example.org',
                checked=stamp.isoformat(), expiration=(stamp + timedelta(days=15)).isoformat(), source=PRIVATE_URL))
            report = dict(name='example.org', checks=[], comparison={'state': 'different'}, connection='address')
            telegram_events.observe_dns(db, self.project, report)
            telegram_events.observe_dns(db, self.project, report)
            archive = snapshots((DAY, 15, PRIVATE_URL), ('2026-11-28', 7, PRIVATE_URL))
            rank_tracker.import_csv(db, self.project, archive, notifications=True)
            rank_tracker.import_csv(db, self.project, archive, notifications=True)
            job = 'a' * 32
            db.execute("INSERT INTO cf_production_operations VALUES (?,?,?,?,'planned','{}')",
                       (job, self.project, 'fixture', 'private-project'))
            db.execute("UPDATE cf_production_operations SET stage='accepted' WHERE id=?", (job,))
            db.execute("UPDATE cf_production_operations SET stage='active' WHERE id=?", (job,))
            db.execute("UPDATE cf_production_operations SET stage='active' WHERE id=?", (job,))
        with patch('telegram_api.send_message', return_value=('sent', 0)) as send:
            self.assertTrue(self.notifier.run_due())
            self.now += 86400
            self.assertTrue(self.notifier.run_due())
            self.assertFalse(self.notifier.run_due())
        self.assertEqual(send.call_count, 2)
        self.assertCountEqual([row['category'] for row in self.notifier.history()],
                              ['domain', 'domain', 'dns', 'rank', 'publish_ok'])

    def test_pausing_category_cancels_waiting_and_rejects_invalid_time(self):
        saved = self.settings(categories=['dns', 'site'])
        with self.store.connect() as db:
            telegram_events.emit(db, 'dns', self.project, now=self.now)
            telegram_events.emit(db, 'site', self.project, now=self.now)
        with self.assertRaisesRegex(ValueError, 'тихих часов'):
            self.notifier.configure(dict(saved, quiet_start='22:00', quiet_end=''))
        self.notifier.configure(dict(saved, categories=['site']))
        self.assertEqual([(row['category'], row['state']) for row in self.notifier.history()],
                         [('site', 'waiting'), ('dns', 'cancelled')])

    def test_budget_alert_uses_actual_cost_and_committed_csv_only(self):
        self.settings(categories=['budget'])
        limit = dict(month='2026-11', currency='USD', amount='10', revision=0)
        cost = dict(day=DAY, currency='USD', kind='cost', category='ai', amount='6')
        with self.store.connect() as db:
            self.assertEqual(finance.budget(db, self.project, limit), {'revision': 1, 'amount': 1000})
            finance.record(db, self.project, cost)
            finance.record(db, self.project, dict(cost, kind='estimate', amount='40'))
            finance.record(db, self.project, dict(cost, currency='EUR', amount='40'))
            finance.record(db, self.project, dict(cost, day='2026-10-27', amount='40'))
        self.assertEqual(self.notifier.history(), [])
        source = b'day,currency,kind,category,amount\n2026-11-27,USD,cost,ai,4.00\n'
        with self.assertRaises(ValueError), self.store.connect() as db:
            finance.import_csv(db, self.project, source + b'2026-11-27,USD,cost,ai,invalid\n')
        self.assertEqual(self.notifier.history(), [])
        with self.store.connect() as db:
            finance.import_csv(db, self.project, source)
            finance.record(db, self.project, cost)
            summary = finance.report(db, self.project, '2026-11')['budgets']
        self.assertEqual(summary, [dict(currency='USD', amount=1000, revision=1, spent=1600, remaining=-600)])
        with self.assertRaises(Conflict), self.store.connect() as db:
            finance.budget(db, self.project, limit)
        with patch('telegram_api.send_message', return_value=('sent', 0)) as send:
            self.assertTrue(self.notifier.run_due())
            send.assert_called_once_with(TOKEN, CHAT, 'SEO Hub Studio\nДостигнут месячный бюджет проекта')


class TelegramTransportTests(TestCase):
    def test_explicit_quota_is_distinct_from_a_temporary_rate_limit(self):
        def response(status, error):
            return SimpleNamespace(status=status, read=lambda size: json.dumps({'error': error}).encode())

        for provider, status, error in (
            ('openai', 429, {'code': 'insufficient_quota', 'message': TOKEN}),
            ('google', 403, {'errors': [{'reason': 'dailyLimitExceeded'}], 'message': TOKEN}),
        ):
            with self.assertRaises(provider_errors.QuotaExhausted) as caught:
                provider_errors.inspect_quota(response(status, error), provider)
            self.assertEqual(caught.exception.provider, provider)
            self.assertNotIn(TOKEN, str(caught.exception))
        self.assertIsNone(provider_errors.inspect_quota(response(429, {'code': 'rate_limit_exceeded'}), 'openai'))
        self.assertIsNone(provider_errors.inspect_quota(response(429, {'errors': [{'reason': 'rateLimitExceeded'}]}),
                                                        'google'))

    def test_posts_to_fixed_endpoint_and_confirms_exact_chat(self):
        with patch('telegram_api.HTTPSConnection') as factory:
            connection = factory.return_value
            answer = connection.getresponse.return_value
            answer.status = 200
            answer.read.return_value = json.dumps({'ok': True, 'result': {'message_id': 12, 'chat': {'id': int(CHAT)}}}).encode()
            self.assertEqual(telegram_api.send_message(TOKEN, CHAT, 'Test delivery'), ('sent', 0))
            factory.assert_called_once_with('api.telegram.org', timeout=8)
            args = connection.request.call_args.args
            self.assertEqual(args[:2], ('POST', f'/bot{TOKEN}/sendMessage'))
            self.assertEqual(json.loads(args[2]), {'chat_id': int(CHAT), 'text': 'Test delivery',
                                                 'link_preview_options': {'is_disabled': True}})
            connection.close.assert_called_once()
            answer.read.return_value = b'{"ok":true,"result":{"message_id":1,"chat":{"id":2}}}'
            self.assertEqual(telegram_api.send_message(TOKEN, CHAT, 'Test delivery'), ('unknown', 0))

    def test_redirect_ambiguous_response_and_throttle_are_never_leaked(self):
        with patch('telegram_api.HTTPSConnection') as factory:
            connection = factory.return_value
            connection.getresponse.return_value = SimpleNamespace(status=302)
            self.assertEqual(telegram_api.send_message(TOKEN, CHAT, 'Test'), ('unknown', 0))
            connection.getresponse.return_value = SimpleNamespace(status=429,
                read=lambda limit: b'{"parameters":{"retry_after":730}}')
            self.assertEqual(telegram_api.send_message(TOKEN, CHAT, 'Test'), ('retry', 730))
            connection.getresponse.side_effect = HTTPException(TOKEN)
            self.assertEqual(telegram_api.send_message(TOKEN, CHAT, 'Test'), ('unknown', 0))
        with self.assertRaisesRegex(ValueError, 'токен'):
            telegram_api.send_message(TOKEN + '/elsewhere', CHAT, 'Test')
