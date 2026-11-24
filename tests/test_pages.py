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

    def test_language_versions_link_reciprocally_and_export(self):
        site = self.change(self.project, action='localize', name='العربية', slug='ar', language='ar', **{'from': ''})
        site['base'] = 'https://example.org/'
        with ZipFile(BytesIO(export(site, self.store.assets))) as archive:
            original = archive.read('index.html')
            translated = archive.read('ar.html')
            sitemap = archive.read('sitemap.xml')
            self.assertIn(b'hreflang="ar" href="https://example.org/ar.html"', original)
            self.assertIn(b'hreflang="x-default" href="https://example.org/"', translated)
            self.assertIn(b'<html lang="ar" dir="rtl">', translated)
            self.assertIn(b'xmlns:xhtml="http://www.w3.org/1999/xhtml"', sitemap)
        with self.assertRaises(ValueError):
            self.change(site, action='localize', name='Duplicate', slug='duplicate', language='AR', **{'from': 'ar'})

    def test_removing_source_keeps_translation_as_independent_page(self):
        site = self.change(self.project, action='create', name='Guide', slug='guide')
        site = self.change(site, action='localize', name='Guia', slug='guia', language='pt-BR', **{'from': 'guide'})
        site = self.change(site, action='remove', slug='guide')
        self.assertEqual(len(site['pages']), 1)
        self.assertNotIn('translation_of', site['pages'][0])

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
