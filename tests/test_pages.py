from hashlib import sha256
from io import BytesIO
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from backup import make_backup, restore_backup, write_asset
from pages import change_page
from render import WEB, export, render
from storage import Conflict, Store

class PageTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.project = self.store.get(self.store.list()[0]['id'])

    def change(self, project, **data):
        return change_page(self.store, dict(data, id=project['id'], revision=project['revision']))

    def test_legacy_project_can_save_without_new_revision(self):
        self.assertNotIn('pages', self.project)
        saved = self.store.save(self.project['id'], dict(self.project, pages=[]), self.project['revision'])
        self.assertEqual(saved, self.project)

    def test_export_navigation_and_each_canonical(self):
        site = self.change(self.project, action='create', name='Guide & FAQ', slug='game-guide')
        site['base'] = 'https://example.org/'
        with ZipFile(BytesIO(export(site, self.store.assets))) as archive:
            self.assertIn(b'href="game-guide.html">Guide &amp; FAQ', archive.read('index.html'))
            self.assertIn(b'<title>Guide &amp; FAQ</title>', archive.read('game-guide.html'))
            self.assertIn(b'rel="canonical" href="https://example.org/game-guide.html"', archive.read('game-guide.html'))
            self.assertIn(b'<loc>https://example.org/game-guide.html</loc>', archive.read('sitemap.xml'))
        html, _ = render(site, self.store.assets, preview=True, slug='game-guide')
        self.assertIn('href="?page="', html)

    def test_copy_unique_ids_removal_and_conflicts(self):
        site = self.change(self.project, action='duplicate', name='Home copy', slug='home-copy')
        self.assertNotEqual(site['blocks'][0]['id'], site['pages'][0]['blocks'][0]['id'])
        with self.assertRaises(ValueError):
            self.change(site, action='create', name='Overlap', slug='home-copy')
        with self.assertRaises(ValueError):
            self.change(site, action='create', name='Reserved', slug='index')
        with self.assertRaises(Conflict):
            self.change(self.project, action='remove', slug='home-copy')
        result = self.change(site, action='remove', slug='home-copy')
        self.assertNotIn('pages', result)

    def test_backup_contains_custom_media_on_additional_page(self):
        site = self.change(self.project, action='create', name='Guide', slug='game-guide')
        payload = (WEB / 'assets' / 'crash.webp').read_bytes()
        name = sha256(payload).hexdigest() + '.webp'
        write_asset(self.store.assets, name, payload)
        site['pages'][0]['blocks'][-1]['image'] = name
        archive = make_backup(site, self.store.assets)
        with TemporaryDirectory() as new_directory:
            other = Store(new_directory)
            restored = restore_backup(archive, other)
            self.assertEqual((other.assets / name).read_bytes(), payload)
            self.assertEqual(restored['pages'][0]['blocks'][-1]['image'], name)
