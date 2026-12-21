from tempfile import TemporaryDirectory
import unittest

from internal_links import apply, suggestions
from pages import change_page
from render import render
from storage import Conflict, Store

class InternalLinksTests(unittest.TestCase):
    def test_related_links_can_be_added_and_rendered(self):
        temp = self.enterContext(TemporaryDirectory())
        store = Store(temp)
        project = next(store.get(row['id']) for row in store.list() if row['name'] == 'Crash Miner')
        for slug in ('guide', 'unrelated'):
            name = 'Crash Miner Guide' if slug == 'guide' else 'Zebra'
            project = change_page(store, {'id': project['id'], 'revision': project['revision'],
                                          'action': 'create', 'name': name, 'slug': slug})
        # The shared site header is excluded from the relevance score.
        self.assertEqual([item['slug'] for item in suggestions(project, '')], ['guide'])
        request = {'id': project['id'], 'revision': project['revision'], 'page': '', 'targets': ['guide']}
        saved = apply(store, request)
        html, _ = render(saved, store.assets)
        self.assertIn('<li><a href="guide.html">Crash Miner Guide</a></li>', html)
        self.assertEqual(suggestions(saved, ''), [])
        with self.assertRaises(Conflict):
            apply(store, request)
