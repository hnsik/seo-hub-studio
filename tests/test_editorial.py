from tempfile import TemporaryDirectory
import unittest

from editorial import edit, review
from pages import change_page
from presets import block
from storage import Conflict, Store

class EditorialTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.store = Store(temp)
        self.project = next(self.store.get(row['id']) for row in self.store.list() if row['name'] == 'Crash Miner')

    def test_preview_is_read_only_and_apply_preserves_url(self):
        project = self.project
        project['blocks'].append(block('links', 'Sources', 'Miner manual|https://example.org/miner'))
        saved = self.store.save(project['id'], project, project['revision'])
        options = dict(id=saved['id'], revision=saved['revision'], find='miner', replacement='Guide')
        report = edit(self.store, options)
        self.assertGreater(report['total'], 0)
        self.assertEqual(self.store.get(saved['id']), saved)
        result = edit(self.store, dict(options, apply=True))['project']
        self.assertEqual(result['blocks'][-1]['body'], 'Guide manual|https://example.org/miner')
        self.assertEqual(self.store.history(saved['id'])[0]['revision'], saved['revision'])
        with self.assertRaises(Conflict):
            edit(self.store, dict(options, apply=True))

    def test_detects_shared_body_and_malformed_rows(self):
        text = 'A complete and sufficiently long paragraph appears on another page without any changes.'
        project = self.project
        project['blocks'].append(block('text', 'Overview', text))
        project['blocks'].append(block('faq', 'Broken FAQ', 'Question only'))
        saved = self.store.save(project['id'], project, project['revision'])
        copy = change_page(self.store, dict(id=saved['id'], revision=saved['revision'], action='duplicate',
                                            slug='copy', name='Copy'))
        report = review(copy)
        self.assertTrue(any('Broken FAQ' in item['message'] for item in report['warnings']))
        self.assertTrue(any({row['page'] for row in group} == {'Crash Miner', 'Copy'}
                            for group in report['duplicates']))
