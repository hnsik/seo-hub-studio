from base64 import b64decode
from hashlib import sha256
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from backup import make_backup, restore_backup, write_asset
from render import export
from storage import Store, clean

class SocialTests(TestCase):
    def test_exported_card_icon_and_backup(self):
        temp = self.enterContext(TemporaryDirectory())
        store = Store(temp)
        project = store.get(store.list()[0]['id'])
        icon = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')
        name = sha256(icon).hexdigest() + '.png'
        write_asset(store.assets, name, icon)
        project = clean(dict(project, base='https://example.org/', social_image=name, favicon=name,
                             social_title='Review "test"', social_alt='Alternative'))
        with ZipFile(BytesIO(export(project, store.assets))) as zip_file:
            doc = zip_file.read('index.html').decode()
            self.assertIn('content="Review &quot;test&quot;"', doc)
            self.assertIn('content="https://example.org/assets/' + name + '"', doc)
            self.assertIn('rel="icon" type="image/png" href="assets/' + name + '"', doc)
            self.assertEqual(zip_file.read('assets/' + name), icon)
        restored = restore_backup(make_backup(project, store.assets), store)
        self.assertEqual(restored['favicon'], name)
        self.assertEqual(restored['social_image'], name)

    def test_validation_rejects_non_image_card_and_icon(self):
        store = Store(self.enterContext(TemporaryDirectory()))
        project = store.get(store.list()[0]['id'])
        with self.assertRaises(ValueError):
            clean(dict(project, social_image='a' * 64 + '.mp4'))
        with self.assertRaises(ValueError):
            clean(dict(project, favicon='crash.webp'))
        with self.assertRaises(ValueError):
            clean(dict(project, favicon_sizes={'72': 'a' * 64 + '.png'}))
        with self.assertRaises(ValueError):
            clean(dict(project, favicon_vector={'symbol': '<path>', 'color': '#aabbcc'}))
        with self.assertRaises(ValueError):
            clean(dict(project, twitter_card='player'))


    def test_imported_png_icon_survives_export_and_backup(self):
        from unittest.mock import patch
        from importer import from_html

        store = Store(self.enterContext(TemporaryDirectory()))
        icon = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')
        oversized = icon[:16] + (513).to_bytes(4, 'big') + icon[20:]
        html = ('<head><meta name="twitter:card" content="summary">'
                '<link rel="icon" type="image/svg+xml" href="/excluded.svg">'
                '<link rel="icon" href="/too-big.png"><link rel="shortcut icon" href="/logo.png"></head>'
                '<h1>With an icon</h1><img src="/not-requested.webp">')
        source = 'https://example.org/page'
        report = {}
        with patch('importer.fetch_resource') as fetch:
            plain = from_html(html, source, report=report)
            fetch.assert_not_called()
            self.assertNotIn('favicon', plain)
            self.assertFalse(report['favicon'])
        with patch('importer.fetch_resource', side_effect=[
            (oversized, 'https://example.org/too-big.png', ''),
            (icon, 'https://example.org/logo.png', ''),
        ]) as fetch:
            imported = store.create(from_html(html, source, report=report, favicon_assets=store.assets))
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         ['https://example.org/too-big.png', 'https://example.org/logo.png'])
        name = sha256(icon).hexdigest() + '.png'
        self.assertEqual(imported['favicon'], name)
        self.assertEqual(imported['twitter_card'], 'summary')
        self.assertTrue(report['favicon'])
        self.assertEqual(imported['blocks'][1]['image'], '')
        with ZipFile(BytesIO(export(imported, store.assets))) as archive:
            self.assertEqual(archive.read('assets/' + name), icon)
            self.assertIn(b'rel="icon" type="image/png"', archive.read('index.html'))
        target = Store(self.enterContext(TemporaryDirectory()))
        restored = restore_backup(make_backup(imported, store.assets), target)
        self.assertEqual(restored['favicon'], name)
        self.assertEqual((target.assets / name).read_bytes(), icon)
