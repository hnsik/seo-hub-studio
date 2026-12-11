import unittest

from app import make_server
import games
from storage import Conflict
from tempfile import TemporaryDirectory

class GameCatalogTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.server = self.enterContext(make_server(self.root))
        self.store = self.server.store

    def test_metrics_require_source_and_check_date(self):
        with self.assertRaises(ValueError):
            games.validate({'name': 'Example', 'rtp': '97'})
        row = games.validate({'name': 'Example', 'rtp': '97,5', 'source': 'https://example.org/game',
                              'verified_on': '2020-02-02'})
        self.assertEqual(row['rtp'], '97.5')
        self.assertEqual(games.validate(dict(row, released_on='2020-02-02'))['released_on'], '2020-02-02')
        with self.assertRaisesRegex(ValueError, 'предшествовать'):
            games.validate(dict(row, released_on='2020-02-03'))

    def test_duplicate_and_concurrent_edit_are_rejected(self):
        with self.store.connect() as db:
            first = games.save(db, {'name': 'Example'})
            with self.assertRaises(Conflict):
                games.save(db, {'name': ' example '})
            updated = games.save(db, dict(first, developer='Studio'))
            self.assertEqual(updated['revision'], 2)
            with self.assertRaises(Conflict):
                games.save(db, dict(first, developer='Stale'))

    def test_csv_import_is_atomic(self):
        with self.assertRaises(ValueError):
            with self.store.connect() as db:
                games.import_csv(db, b'name,rtp\nFirst,\nSecond,97\n')
        with self.store.connect() as db:
            self.assertEqual(games.listing(db)['total'], 0)
            result = games.import_csv(db, b'name,developer\nFirst,Studio\n first ,Duplicate\n')
            self.assertEqual(result, {'imported': 1, 'skipped': 1})
            self.assertIn(b'First', games.export_csv(db))

    def test_projects_reference_source_and_context_excludes_private_notes(self):
        game = games.validate({'name': 'Sample', 'description': 'Review', 'rules': 'Rules',
                               'verified_on': '2020-03-03', 'rtp': '97', 'source': 'https://example.org/official',
                               'notes': 'Private editorial notes'})
        created = self.store.create(games.make_project(game, 1))
        self.assertTrue(any('RTP|97%' in block['body'] for block in created['blocks']))
        self.assertTrue(any('https://example.org/official' in block['body'] for block in created['blocks']))
        self.assertNotIn('Private editorial notes', games.ai_context(game))
