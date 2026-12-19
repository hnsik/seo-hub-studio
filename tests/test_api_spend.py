from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase

from app import make_server
import api_spend
import finance
from storage import Conflict

START = int(datetime(2026, 11, 27, 12, tzinfo=UTC).timestamp())
KEY = ('openai', 'studio-fixture', 'text')


class ApiSpendTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = self.enterContext(make_server(directory))
        self.store = self.app.store
        self.project, self.other = (row['id'] for row in self.store.list()[:2])

    def rate(self, key=KEY, *, amount='0.025', currency='USD', revision=0):
        provider, model, operation = key
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            return api_spend.set_rate(db, dict(provider=provider, model=model, operation=operation, amount=amount,
                                               currency=currency, revision=revision))

    def limit(self, *, scope='project', period='day', amount='0.05', currency='USD', project=None):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            api_spend.set_limit(db, project or self.project, dict(scope=scope, provider='openai', period=period,
                                                                    amount=amount, currency=currency, revision=0))

    def quote(self, project=None, key=KEY, clock=START):
        with self.store.connect() as db:
            return api_spend.evaluate(db, project or self.project, key, api_spend.utc_day(clock))

    def settle(self, ident, amount):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            return api_spend.settle(db, self.project, dict(event=ident, actual=amount, confirmed=True), clock=START)

    def test_uses_exact_local_amount_and_rejects_a_price_changed_after_approval(self):
        self.assertIsNone(self.quote())
        self.rate(amount='0.000003')
        before = self.quote()
        self.assertEqual(before['micros'], 3)
        self.rate(amount='0.000004', revision=1)
        with self.assertRaisesRegex(Conflict, 'оценку'):
            api_spend.reserve(self.store, self.project, KEY, before['confirmation'], START)
        current = self.quote()
        self.assertNotEqual(before['confirmation'], current['confirmation'])
        self.assertEqual(current['micros'], 4)

    def test_ledger_budget_counts_actual_costs_and_sums_reservations_before_provider(self):
        with self.store.connect() as db:
            finance.budget(db, self.project, dict(month='2026-11', currency='USD', amount='0.05', revision=0))
        with self.store.connect() as db:
            expense = dict(day='2026-11-27', currency='USD', category='seo', amount='0.01', kind='cost')
            finance.record(db, self.project, expense)
            finance.record(db, self.project, dict(expense, kind='estimate', amount='0.99'))
            finance.record(db, self.project, dict(expense, kind='cost', currency='EUR', amount='0.99'))
        with self.assertRaisesRegex(Conflict, 'оценку'):
            self.quote()
        self.rate(amount='0.04')
        identity = api_spend.reserve(self.store, self.project, KEY, self.quote()['confirmation'], START)
        with self.assertRaisesRegex(Conflict, 'лимите проекта'):
            self.quote()
        api_spend.complete(self.store, identity, 'estimated')
        first = self.settle(identity, '0.02')
        self.assertEqual(first, self.settle(identity, '0.02'))
        with self.assertRaises(Conflict):
            self.settle(identity, '0.03')
        with self.store.connect() as db:
            result = finance.report(db, self.project, '2026-11')
            totals = next(row for row in result['totals'] if row['currency'] == 'USD')
            self.assertEqual(totals['cost'], 3)
            self.assertEqual(result['budgets'][0]['remaining'], 2)

    def test_shared_provider_cap_allows_at_most_one_concurrent_request(self):
        self.rate(amount='0.03')
        self.limit(scope='provider', amount='0.05')
        confirmations = {ident: self.quote(ident)['confirmation'] for ident in (self.project, self.other)}
        start = Barrier(2)

        def submit(project):
            start.wait(timeout=5)
            try:
                return api_spend.reserve(self.store, project, KEY, confirmations[project], START)
            except Conflict as exc:
                self.assertIn('лимите провайдера', str(exc))
                return None

        with ThreadPoolExecutor(max_workers=2) as worker:
            results = list(worker.map(submit, confirmations))
        self.assertEqual(sum(result is not None for result in results), 1)
        with self.store.connect() as db:
            pending = db.execute("SELECT estimate,state FROM api_spend").fetchall()
            self.assertEqual([tuple(row) for row in pending], [(30000, 'reserved')])

    def test_unconfirmed_response_retains_reserve_and_day_rollover_does_not_drop_monthly_cap(self):
        self.rate(amount='0.04')
        self.limit(amount='0.04')
        self.limit(scope='provider', period='month', amount='0.05')
        quote = self.quote()
        ident = api_spend.reserve(self.store, self.project, KEY, quote['confirmation'], START)
        with self.assertRaisesRegex(Conflict, 'выполняется'):
            self.settle(ident, '0')
        api_spend.complete(self.store, ident, 'uncertain')
        with self.assertRaisesRegex(Conflict, 'лимите проекта'):
            self.quote()
        with self.assertRaisesRegex(Conflict, 'лимите провайдера'):
            self.quote(clock=START + 86400)
        self.settle(ident, '0')
        self.assertEqual(self.quote()['micros'], 40000)
        with self.store.connect() as db:
            result = api_spend.report(db, self.project, clock=START)
            self.assertEqual(result['totals'][0]['pending_micros'], 0)
            self.assertEqual(result['events'][0]['state'], 'settled')
            self.assertEqual(finance.report(db, self.project, '2026-11')['total'], 0)

    def test_currency_and_budget_project_prevent_bypassing_the_limit(self):
        self.rate()
        self.limit(currency='EUR', amount='1')
        with self.assertRaisesRegex(Conflict, 'валюте'):
            self.quote()
        with self.store.connect() as db:
            with self.assertRaisesRegex(Conflict, 'проект'):
                api_spend.evaluate(db, None, KEY, api_spend.utc_day(START))
        self.assertEqual(self.quote(self.other)['currency'], 'USD')
