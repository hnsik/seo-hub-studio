from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from backup import make_backup, restore_backup
from logos import clean_logo
from presets import block, project
from render import mobile_performance, site_files
from storage import Store, clean


class LogoTests(TestCase):
    def test_logo_rejects_untrusted_values_and_preserves_legacy_header(self):
        for value in ({'text': 'A', 'symbol': '<script>'}, {'text': 'B', 'height': True},
                      {'text': 'C', 'color': '#abc123;display:none'}):
            with self.subTest(logo=value), self.assertRaises(ValueError):
                clean_logo(value)
        self.assertEqual(clean_logo({'height': 55, 'color': '#aabbcc'}), {})
        legacy = project('Brand', '', '#112233', '#6644aa', [block('header', 'Original')])
        self.assertNotIn('logo', clean(legacy))
        with self.assertRaises(ValueError):
            clean(dict(legacy, logo={'asset': 'https://example.com/image.png'}))

    def test_graphic_only_logo_is_in_backup_and_has_an_accessible_name(self):
        data = (Path(__file__).resolve().parents[1] / 'web/assets/avia.webp').read_bytes()
        filename = sha256(data).hexdigest() + '.webp'
        with TemporaryDirectory() as source, TemporaryDirectory() as target:
            store = Store(source)
            (store.assets / filename).write_bytes(data)
            site = project('Brand', '', '#112233', '#6644aa', [block('header', 'Original')])
            saved = store.create(dict(site, logo={'asset': filename, 'alt': 'Brand mark', 'height': 52}))
            restored_store = Store(target)
            restored = restore_backup(make_backup(saved, store.assets), restored_store)
            self.assertEqual(saved['logo'], restored['logo'])
            files = site_files(restored, restored_store.assets)
            self.assertEqual(files[f'assets/{filename}'].read_bytes(), data)
            self.assertIn(b'alt="Brand mark" height="52"', files['index.html'])
            resources = mobile_performance(restored, restored_store.assets)['resources']
            self.assertIn(filename, [item['name'] for item in resources])
