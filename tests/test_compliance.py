from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app import make_server
import compliance
from storage import Conflict


def finding(project, **changes):
    return dict(dict(country='GB', category='advertising', status='restricted', material=True,
                     source='https://authority.example/rules', note='Confirmed material restriction.',
                     checked='2026-01-02', project_revision=project['revision'], version=0), **changes)


class ComplianceTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.store = self.enterContext(make_server(self.root)).store
        self.project = self.store.get(self.store.list()[0]['id'])
        self.ident = self.project['id']

    def test_review_history_scope_revision_and_explicit_release(self):
        with self.store.connect() as db:
            view = compliance.overview(db, self.project, 'GB')
            self.assertEqual(len(view['categories']), 9)
            self.assertTrue(all(r['review'] is None for r in view['categories']))
            self.assertTrue(any(r['observation'] for r in view['categories']))
            compliance.record(db, self.ident, finding(self.project))
            with self.assertRaises(Conflict):
                compliance.record(db, self.ident, finding(self.project))
            with self.assertRaises(Conflict):
                compliance.record(db, self.ident, finding(self.project, version=1, project_revision=100))
        with make_server(self.root) as reopened, reopened.store.connect() as db:
            self.assertEqual(compliance.index(db, self.ident)['countries'], ['GB'])
            self.assertEqual(compliance.blocking(db, 'other'), [])
            self.assertEqual(compliance.history(db, self.ident, 'US', 'advertising'), [])
            compliance.record(db, self.ident, finding(self.project, version=1, status='review', material=False))
            with self.assertRaises(compliance.Restricted):
                compliance.allow_automatic(db, self.ident)
            with self.assertRaises(ValueError):
                compliance.record(db, self.ident, finding(self.project, version=2, checked='2025-01-01', status='allowed',
                                                          material=False, resolved=True))
            compliance.record(db, self.ident, finding(self.project, version=2, status='allowed', material=False, resolved=True))
            compliance.allow_automatic(db, self.ident)
            self.assertEqual([r['hold'] for r in compliance.history(db, self.ident, 'GB', 'advertising')], [0, 1, 1])

    def test_public_source_change_never_clears_material_restriction(self):
        raw = finding(self.project)
        with self.store.connect() as db:
            compliance.record(db, self.ident, raw)
        context = dict(country='GB', category='advertising', version=1)
        source = 'https://authority.example/policy'
        with patch('compliance.fetch_html', side_effect=[('<p>One rule</p>', source), ('<p>A revised rule</p>', source)]):
            self.assertFalse(compliance.check_source(self.store, self.ident, context)['changed'])
            self.assertTrue(compliance.check_source(self.store, self.ident, context)['changed'])
        with self.store.connect() as db:
            rows = compliance.overview(db, self.project, 'GB')['categories']
            review = next(r['review'] for r in rows if r['key'] == 'advertising')
            self.assertTrue(review['source_check']['changed'])
            self.assertEqual(review['source_check']['final_url'], source)
            self.assertTrue(compliance.blocking(db, self.ident))
            compliance.record(db, self.ident, finding(self.project, version=1, status='review', material=False))
        with patch('compliance.fetch_html') as network, self.assertRaises(ValueError):
            compliance.check_source(self.store, self.ident, context)
        network.assert_not_called()

    def test_invalid_evidence_leaves_register_empty(self):
        with self.store.connect() as db:
            for changes in (dict(country='XX'), dict(category='other'), dict(source='javascript:bad'),
                            dict(source=''), dict(checked='bad'), dict(status='unknown'), dict(resolved=True)):
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    compliance.record(db, self.ident, finding(self.project, **changes))
            self.assertEqual(compliance.index(db, self.ident), dict(countries=[], holds=[]))
