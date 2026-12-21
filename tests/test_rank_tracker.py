import csv
from io import StringIO
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import make_server
from rank_tracker import FIELDS, history, import_csv, series_list


def snapshots(*observations, device='mobile'):
    output = StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(FIELDS)
    for day, rank, result in observations:
        writer.writerow([day, 'google', 'DE', 'de', device, 'Test Query', 'Example.org',
                         'https://example.org/', rank, result])
    return output.getvalue().encode()


class RankTrackerTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.server = self.enterContext(make_server(root))
        self.projects = self.server.store.list()
        self.project = self.projects[0]['id']
        self.db = self.enterContext(self.server.store.connect())

    def test_observations_preserve_order_and_distinguish_url_changes(self):
        first = 'https://example.org/a'
        second = 'https://www.example.org/b'
        self.assertEqual(import_csv(self.db, self.project, snapshots(
            ('2026-10-05', 3, first),
            ('2026-10-01', 8, first),
            ('2026-10-03', None, ''),
            ('2026-10-02', 5, second),
            ('2026-10-04', 6, second),
        )), 5)
        series = series_list(self.db, self.project, 0)['series'][0]
        report = history(self.db, self.project, series['id'], 0)
        self.assertEqual(report['best'], 3)
        self.assertEqual(report['change'], 3)
        self.assertEqual([row['event'] for row in report['rows']],
                         ['changed', 'appeared', 'disappeared', 'changed', 'appeared'])
        self.assertEqual(report['rows'][2]['previous_url'], second)

        import_csv(self.db, self.project, snapshots(('2026-10-05', 4, first)))
        self.assertEqual(history(self.db, self.project, series['id'], 0)['total'], 5)
        self.assertEqual(history(self.db, self.project, series['id'], 0)['best'], 4)
        import_csv(self.db, self.project, snapshots(('2026-10-05', 17, first), device='desktop'))
        self.assertEqual(series_list(self.db, self.project, 0)['total'], 2)
        with self.assertRaises(KeyError):
            history(self.db, self.projects[1]['id'], series['id'], 0)

    def test_conflicting_import_does_not_save_a_partial_series(self):
        first = 'https://example.org/a'
        with self.assertRaisesRegex(ValueError, 'две разные позиции'):
            import_csv(self.db, self.project, snapshots(('2026-10-05', 4, first), ('2026-10-05', 5, first)))
        with self.assertRaisesRegex(ValueError, 'домену'):
            import_csv(self.db, self.project, snapshots(('2026-10-05', 1, 'https://example.org.other.net/a')))
        self.assertEqual(series_list(self.db, self.project, 0)['total'], 0)
