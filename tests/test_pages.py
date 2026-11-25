from hashlib import sha256
import json
import re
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

    def test_noindex_keeps_navigation_and_filters_sitemap_and_hreflang(self):
        site = self.change(self.project, action='localize', name='French', slug='fr', language='fr')
        site = self.change(site, action='localize', name='German', slug='de', language='de')
        site['base'] = 'https://example.org/'
        site['noindex'] = True
        saved = self.store.save(site['id'], site, site['revision'])
        self.assertTrue(self.store.get(saved['id'])['noindex'])
        with ZipFile(BytesIO(export(saved, self.store.assets))) as archive:
            home = archive.read('index.html').decode()
            self.assertIn('name="robots" content="noindex"', home)
            self.assertIn('href="fr.html"', home)
            self.assertNotIn('rel="alternate"', home)
            self.assertNotIn('application/ld+json', home)
            french = archive.read('fr.html').decode()
            self.assertNotIn('name="robots" content="noindex"', french)
            self.assertIn('hreflang="de" href="https://example.org/de.html"', french)
            self.assertIn('hreflang="x-default" href="https://example.org/fr.html"', french)
            self.assertNotIn(b'<loc>https://example.org/</loc>', archive.read('sitemap.xml'))
            self.assertIn(b'<loc>https://example.org/fr.html</loc>', archive.read('sitemap.xml'))
            self.assertIn(b'Sitemap: https://example.org/sitemap.xml', archive.read('robots.txt'))
        for page in saved['pages']:
            page['noindex'] = True
        with ZipFile(BytesIO(export(saved, self.store.assets))) as archive:
            self.assertNotIn('sitemap.xml', archive.namelist())
            self.assertEqual(archive.read('robots.txt'), b'User-agent: *\nAllow: /\n')

    def test_export_structured_metadata_is_safe_and_404_is_replaceable(self):
        site = dict(self.project, base='https://example.org/', title='Guide </script><p>unsafe</p>')
        html, _ = render(site, self.store.assets)
        payload = re.search(r'<script type="application/ld\+json">(.*?)</script>', html).group(1)
        document = json.loads(payload)['@graph'][1]
        self.assertEqual(document['name'], site['title'])
        self.assertEqual(document['url'], 'https://example.org/')
        self.assertNotIn('<', payload)
        self.assertNotIn('application/ld+json', render(site, self.store.assets, preview=True)[0])
        with ZipFile(BytesIO(export(site, self.store.assets))) as archive:
            error = archive.read('404.html')
            self.assertIn(b'<h1>404', error)
            self.assertIn(b'href="/"', error)
            self.assertNotIn(b'404.html', archive.read('sitemap.xml'))

        custom = self.change(self.project, action='create', name='Custom error', slug='404')
        custom['base'] = site['base']
        with ZipFile(BytesIO(export(custom, self.store.assets))) as archive:
            error = archive.read('404.html')
            self.assertIn(b'<h1>Custom error</h1>', error)
            self.assertIn(b'<meta name="robots" content="noindex">', error)
            self.assertIn(b'href="/site.css"', error)
            self.assertNotIn(b'404.html', archive.read('sitemap.xml'))
            self.assertNotIn(b'rel="canonical"', error)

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
