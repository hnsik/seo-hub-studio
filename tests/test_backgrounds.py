from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from backgrounds import clean_layers
from backup import make_backup, restore_backup
from presets import block, project
from render import media_names, mobile_audit, mobile_performance, site_files
from storage import Store


class BackgroundTests(TestCase):
    def test_only_local_assets_and_safe_layer_values_are_accepted(self):
        for invalid in ([{'kind': 'image', 'asset': 'https://example.com/a.webp'}],
                        [{'kind': 'image', 'asset': '../pickaxe.webp'}], [{'kind': 'image', 'repeat': 'false'}],
                        [{'kind': 'video', 'asset': 'pickaxe.webp'}],
                        [{'kind': 'image', 'asset': '0' * 64 + '.mp4'}],
                        [{'kind': 'gradient', 'end': '#123456;display:none'}], [{'kind': 'snow', 'depth': True}],
                        [{'kind': 'solid'}] * 6):
            with self.subTest(layers=invalid), self.assertRaises(ValueError):
                clean_layers(invalid)

    def test_background_asset_backup_and_mobile_accounting(self):
        data = (Path(__file__).resolve().parents[1] / 'web/assets/avia.webp').read_bytes()
        filename = sha256(data).hexdigest() + '.webp'
        with TemporaryDirectory() as first, TemporaryDirectory() as second:
            store = Store(first)
            (store.assets / filename).write_bytes(data)
            banner = block('hero', 'Title')
            banner['layout'] = {'mobile': {'background': [{'kind': 'image', 'asset': filename}]},
                                'desktop': {'background': [{'kind': 'image', 'asset': 'pickaxe.webp',
                                                            'movement': 'parallax'}]}}
            saved = store.create(project('Background test', '', '#112233', '#6644aa', [banner]))
            restored_store = Store(second)
            restored = restore_backup(make_backup(saved, store.assets), restored_store)
            self.assertEqual(media_names(restored), {filename, 'pickaxe.webp'})
            self.assertEqual((restored_store.assets / filename).read_bytes(), data)
            self.assertTrue(mobile_audit(restored, restored_store.assets)[1][1])
            mobile = [item['name'] for item in mobile_performance(restored, restored_store.assets)['resources']]
            self.assertIn(filename, mobile)
            self.assertNotIn('pickaxe.webp', mobile)
            self.assertIn('site-motion.js', site_files(restored, restored_store.assets))
            restored['motion'] = False
            self.assertNotIn('site-motion.js', site_files(restored, restored_store.assets))
