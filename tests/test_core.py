from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from presets import presets
from render import audit, export, render
from storage import Conflict, Store, clean

class CoreTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = Store(self.root)

    def test_seed_persistence_and_templates(self):
        self.assertEqual(len(presets()), 11)
        for template in presets():
            clean(template)
        self.assertEqual({p['name'] for p in self.store.list()},
                         {'Aviamasters', 'Crash Miner', 'Falling Pickaxe'})
        self.assertEqual(Store(self.root).list(), self.store.list())

    def test_version_conflict_restore(self):
        original = self.store.get(self.store.list()[0]['id'])
        changed = dict(original, name='Новое имя')
        saved = self.store.save(original['id'], changed, original['revision'])
        self.assertEqual(saved['revision'], 2)
        with self.assertRaises(Conflict):
            self.store.save(original['id'], original, original['revision'])
        restored = self.store.restore(original['id'], 1, 2)
        self.assertEqual(restored['name'], original['name'])
        self.assertEqual(restored['revision'], 3)

    def test_all_artwork_exports_and_has_alt(self):
        for p in presets()[:3]:
            p['base'] = 'https://example.org'
            project = clean(p)
            html, assets = render(project, self.store.assets)
            self.assertEqual(len(assets), 1)
            self.assertIn('rel="canonical"', html)
            self.assertTrue(all(ok for _, ok in audit(project, self.store.assets)))
            with ZipFile(BytesIO(export(project, self.store.assets))) as zip_file:
                self.assertIsNone(zip_file.testzip())
                self.assertEqual(len(zip_file.namelist()), 6)
                self.assertIn('404.html', zip_file.namelist())
                self.assertIn(b'https://example.org/', zip_file.read('sitemap.xml'))

    def test_malicious_values_are_escaped(self):
        p = presets()[0]
        p['blocks'][1].update(title='<script>alert(1)</script>', url='javascript:alert(1)')
        html, _ = render(clean(p), self.store.assets)
        self.assertNotIn('<script>', html)
        self.assertNotIn('javascript:', html)
        self.assertIn('noindex', html)
        p['blocks'][1]['image'] = '../other.png'
        with self.assertRaises(ValueError):
            clean(p)

if __name__ == '__main__':
    unittest.main()
