from tempfile import TemporaryDirectory
from unittest import TestCase

from link_manager import listing, update
from presets import block
from storage import Store, Conflict

class LinkManagerTests(TestCase):
    def test_edit_list_preserves_other_links_and_rejects_stale_revision(self):
        store = Store(self.enterContext(TemporaryDirectory()))
        project = store.get(store.list()[0]['id'])
        links = block('links', 'References', 'First|https://example.org/a\r\nSecond|https://example.org/b')
        project['blocks'].append(links)
        project = store.save(project['id'], project, project['revision'])
        row, = listing(project, 'example.org/b')['items']
        params = dict(id=project['id'], revision=project['revision'], block=row['block'],
                      line=row['line'], previous=row['url'], url='https://example.org/updated')
        with self.assertRaises(ValueError):
            update(store, dict(params, url='javascript:void(0)'))
        changed = update(store, params)
        self.assertEqual(changed['blocks'][-1]['body'],
                         'First|https://example.org/a\r\nSecond|https://example.org/updated')
        with self.assertRaises(Conflict):
            update(store, params)
