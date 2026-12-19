from tempfile import TemporaryDirectory
from unittest import TestCase

from app import make_server
import backlinks


HEADER = b'source_url,target_url,anchor,rel\n'
FIRST = HEADER + (
    b'https://News.example:443/a#first,https://example.org/guide,=Guide,nofollow\n'
    b'https://news.example/a,https://example.org/guide,Guide,sponsored\n'
    b'https://other.example/b,https://example.org/,Source,\n'
)
SECOND = HEADER + b'https://new.example/b,https://example.org/,New,\n'


class BacklinkTests(TestCase):
    def test_reports_are_idempotent_and_changes_use_complete_evidence(self):
        directory = self.enterContext(TemporaryDirectory())
        with make_server(directory) as server, server.store.connect() as db:
            project, other, *_ = (row['id'] for row in server.store.list())
            params = dict(provider='CSV source', scope='example.org', day='2026-10-01', complete='1')
            first = backlinks.import_report(db, project, params, FIRST)
            self.assertEqual(first['total'], 2)
            repeated = backlinks.import_report(db, project, params, FIRST)
            self.assertTrue(repeated['repeated'])
            self.assertEqual(repeated['id'], first['id'])
            self.assertIn(b"'=Guide", backlinks.export(db, project, first['id']))
            backlinks.import_report(db, project, dict(params, day='2026-10-10', scope='separate report'), SECOND)
            second = backlinks.import_report(db, project, dict(params, day='2026-10-12', complete='0'), SECOND)
            report = backlinks.view(db, project, second['id'], 'all', '', 0)
            self.assertEqual(report['baseline'], '2026-10-01')
            self.assertEqual(report['counts']['new'], 1)
            self.assertEqual(report['counts']['unconfirmed'], 2)
            self.assertEqual(report['counts']['lost'], 0)
            filtered = backlinks.view(db, project, second['id'], 'unconfirmed', 'news', 0)
            self.assertEqual(filtered['total'], 1)
            self.assertEqual(filtered['rows'][0]['anchors'], ['=Guide', 'Guide'])
            third = backlinks.import_report(db, project, dict(params, day='2026-10-20'), HEADER)
            self.assertEqual(backlinks.view(db, project, third['id'], 'all', '', 0)['counts']['lost'], 1)
            self.assertEqual(backlinks.listing(db, other, 0)['total'], 0)
            with self.assertRaises(KeyError):
                backlinks.view(db, other, first['id'], 'all', '', 0)

    def test_invalid_import_keeps_history_empty(self):
        directory = self.enterContext(TemporaryDirectory())
        with make_server(directory) as server, server.store.connect() as db:
            project = server.store.list()[0]['id']
            params = dict(provider='CSV', scope='example.org', day='2026-10-01', complete='1')
            with self.assertRaisesRegex(ValueError, 'Строка'):
                backlinks.import_report(db, project, params, FIRST + b'javascript:alert(1),https://example.org/,Bad,\n')
            self.assertEqual(backlinks.listing(db, project, 0)['total'], 0)
