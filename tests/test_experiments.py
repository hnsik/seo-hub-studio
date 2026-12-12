from datetime import date
from tempfile import TemporaryDirectory
from unittest import TestCase

import experiments
from app import make_server
from storage import Conflict


class ExperimentTests(TestCase):
    today = date(2026, 12, 12)

    def setUp(self):
        self.data = dict(start='2026-10-01', end='2026-10-10', dimension='layout',
                         metric='conversion', split=50, minimum=100,
                         a=dict(visitors=1000, events=100), b=dict(visitors=1000, events=200))

    def test_intervals_and_reversal(self):
        result = experiments.compare(self.data, self.today)
        self.assertEqual(result['status'], 'b')
        self.assertAlmostEqual(result['a']['low'], .0829, places=3)
        self.assertAlmostEqual(result['a']['high'], .1202, places=3)
        self.assertGreater(result['low'], 0)
        self.data['a'], self.data['b'] = self.data['b'], self.data['a']
        reverse = experiments.compare(self.data, self.today)
        self.assertEqual(reverse['status'], 'a')
        self.assertAlmostEqual(reverse['low'], -result['high'])

    def test_gates_even_for_extreme_differences(self):
        self.data['a']['events'] = 0
        self.data['b']['events'] = 1000
        for expected, change in [('active', dict(end=self.today.isoformat())),
                                 ('small', dict(minimum=1001)), ('imbalance', dict(split=90)),
                                 ('uncertain', dict(b=dict(visitors=1000, events=0)))]:
            self.assertEqual(experiments.compare(dict(self.data, **change), self.today)['status'], expected)

    def test_invalid_observations(self):
        for change in [dict(a=dict(visitors=1, events=2)), dict(b=dict(visitors=0, events=0)),
                       dict(split=True), dict(minimum=-1), dict(metric='other'), dict(end='2025-01-01')]:
            with self.assertRaises(ValueError):
                experiments.compare(dict(self.data, **change), self.today)

    def test_snapshots_are_idempotent_and_revision_checked(self):
        root = self.enterContext(TemporaryDirectory())
        store = self.enterContext(make_server(root)).store
        a, b = store.list()[:2]
        self.data['a'].update(a)
        self.data['b'].update(b)
        with store.connect() as db:
            report = experiments.record(db, self.data)
        with store.connect() as db:
            self.assertEqual(experiments.record(db, self.data), report)
            self.assertEqual(experiments.history(db, a['id']), [report])
            self.assertFalse(experiments.history(db, b['id']))
        project = store.get(b['id'])
        project['name'] = 'Updated B'
        store.save(b['id'], project, b['revision'])
        with self.assertRaises(Conflict), store.connect() as db:
            experiments.record(db, self.data)
        with store.connect() as db:
            self.assertEqual(experiments.history(db, a['id']), [report])

    def test_csv_validates_unique_visitors_dates_and_threshold(self):
        def load(body):
            return experiments.read_observations(b'date,visitor,variant,load_ms\n' + body,
                                                 'fast', '2026-01-01', '2026-01-31')
        first = b'2026-01-02,x,A,2500\n'
        data = load(first + b'2026-01-02,y,B,2501\n')
        self.assertEqual(data, {'a': {'visitors': 1, 'events': 1}, 'b': {'visitors': 1, 'events': 0}})
        for row in (b'2026-01-03,x,B,32', b'2026-02-01,y,B,32', b'2026-01-03,y,B,0', b''):
            with self.assertRaises(ValueError):
                load(first + row)
