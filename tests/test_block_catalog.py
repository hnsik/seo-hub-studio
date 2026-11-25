from hashlib import sha256
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from io import BytesIO
import unittest

from backup import make_backup, restore_backup
from block_catalog import VARIANTS
from link_manager import listing
from presets import TYPES, block, project
from render import WEB, audit, export, render
from site_audit import check_site
from storage import Store


class BlockCatalogTests(unittest.TestCase):
    def test_every_variant_survives_save_and_appears_in_export(self):
        with TemporaryDirectory() as folder:
            store = Store(folder)
            self.assertGreaterEqual(len(TYPES), 50)
            blocks = [block(kind, label) for kind, label in TYPES.items()]
            ident = store.create(project('Catalog', 'Description', '#000000', '#ffffff', blocks))['id']
            saved = store.get(ident)
            self.assertEqual(saved['blocks'], blocks)
            with ZipFile(BytesIO(export(saved, store.assets))) as archive:
                html = archive.read('index.html').decode()
            for item in blocks:
                if item['kind'] in VARIANTS:
                    marker = ' data-block="' + item['id'] + '"'
                    self.assertEqual(html.count(marker), 1, item['kind'])

    def test_gallery_backup_and_link_audit(self):
        with TemporaryDirectory() as folder:
            store = Store(folder)
            content = (WEB / 'assets' / 'avia.webp').read_bytes()
            name = sha256(content).hexdigest() + '.webp'
            (store.assets / name).write_bytes(content)
            site = project('Site', 'Description', '#000000', '#ffffff', [
                block('split_hero', 'Page'),
                block('gallery', 'Gallery', name + '|A < B'),
                block('navigation', 'Navigation', 'Guide|missing.html'),
                block('rich_text', 'Chapter', 'First\n\nSecond'),
                block('contents', 'Contents'),
            ])
            html, assets = render(site, store.assets)
            self.assertIn('alt="A &lt; B"', html)
            self.assertIn('href="#block-' + site['blocks'][3]['id'], html)
            self.assertEqual({path.name for path in assets}, {name})
            self.assertTrue(dict(audit(site, store.assets))['Один непустой H1'])
            self.assertEqual(listing(site)['total'], 1)
            self.assertIn('missing.html', str(check_site(site, store.assets)))
            data = make_backup(site, store.assets)
            with TemporaryDirectory() as destination:
                target = Store(destination)
                restored = restore_backup(data, target)
                self.assertEqual(restored['blocks'][1]['body'], name + '|A < B')
                self.assertEqual((target.assets / name).read_bytes(), content)
