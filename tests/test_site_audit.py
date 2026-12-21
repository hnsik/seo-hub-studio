from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pages import change_page
from site_audit import check_site
from storage import Store

class SiteAuditTests(unittest.TestCase):
    def test_checks_duplicate_metadata_and_missing_page(self):
        with TemporaryDirectory() as folder:
            store = Store(folder)
            p = store.get(store.list()[0]['id'])
            p = change_page(store, {'id': p['id'], 'revision': p['revision'], 'action': 'duplicate',
                                    'slug': 'copy', 'name': 'Copy'})
            p['blocks'][1]['url'] = 'not-found.html'
            p['blocks'][1]['button'] = 'Link'
            report = check_site(p, Path(folder))
        self.assertEqual(report['pages'], 2)
        self.assertEqual(sum('Повторяется заголовок' in entry['message'] for entry in report['findings']), 2)
        self.assertIn({'page': 'index.html', 'message': 'Указана отсутствующая страница: not-found.html',
                       'level': 'error'}, report['findings'])

    def test_check_generated_navigation(self):
        with TemporaryDirectory() as folder:
            store = Store(folder)
            p = store.get(store.list()[0]['id'])
            p = change_page(store, {'id': p['id'], 'revision': p['revision'], 'action': 'create',
                                    'slug': 'guide', 'name': 'Guide'})
            p['blocks'][1]['url'] = 'guide.html'
            p['blocks'][1]['button'] = 'Guide'
            self.assertFalse(any(item['level'] == 'error' for item in check_site(p, Path(folder))['findings']))
