from io import BytesIO
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import bulk_updates
import components
from app import make_server
from backup import make_backup, restore_backup
from demo import clean_demo, clean_demo_url
from icons import clean_icon
from presets import block, project
from render import export, mobile_performance


class DemoComponentTests(TestCase):
    def test_demo_requires_public_https_and_explicit_approval(self):
        for value in ('http://example.com', 'https://example.com:8443', 'https://localhost',
                      'https://127.0.0.1', 'https://0x7f000001', 'https://host.internal',
                      'https://user@example.com', 'https://example.com\\@localhost', 'javascript:alert(0)'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                clean_demo_url(value)
        source = 'https://example.com/about'
        self.assertEqual(clean_demo({'source': source, 'approved': False}), {'source': source})
        with self.assertRaises(ValueError):
            clean_demo({'source': source, 'approved': True})
        with self.assertRaises(ValueError):
            clean_demo({'source': source, 'approved': 'true'})

    def test_backup_component_and_bulk_replacement_preserve_demo_and_svg_settings(self):
        with TemporaryDirectory() as directory, make_server(directory) as server:
            store = server.store
            demo = block('demo', 'Demo')
            demo['demo'] = {'embed': 'https://example.com/embed', 'source': 'https://example.com/about', 'approved': True}
            icon = block('svg_icon', 'Symbol')
            icon['icon'] = {'name': 'shield', 'size': 64}
            saved = store.create(project('Components', '', '#112233', '#6644aa', [demo, icon]))
            restored = restore_backup(make_backup(saved, store.assets), store)
            self.assertEqual(restored['blocks'], saved['blocks'])
            with ZipFile(BytesIO(export(restored, store.assets))) as archive:
                self.assertIn('site-demo.js', archive.namelist())
                html = archive.read('index.html').decode()
                self.assertIn('aria-hidden="true"', html)
                self.assertNotIn('<iframe', html)
            sizes = mobile_performance(restored, store.assets)
            self.assertIn('site-demo.js', [resource['name'] for resource in sizes['resources']])

            target_demo, target_icon = block('demo', 'Demo'), block('svg_icon', 'Symbol')
            target = store.create(project('Target', '', '#112233', '#6644aa', [target_demo, target_icon]))
            with ZipFile(BytesIO(export(target, store.assets))) as archive:
                self.assertNotIn('site-demo.js', archive.namelist())
            for original, dest, key in [(demo, target_demo, 'demo'), (icon, target_icon, 'icon')]:
                with store.connect() as db:
                    component = components.save(db, restored, {'block': original['id'], 'name': original['title']})
                request = {'component': component['id'], 'blocks': [{'project': target['id'], 'block': dest['id']}]}
                _, changed, diff = bulk_updates.replace_components(store, {target['id']: target}, request)[0]
                result = next(item for item in changed['blocks'] if item['id'] == dest['id'])
                self.assertEqual(result[key], original[key])
                self.assertEqual(len(diff), 1)

            for invalid in ({'name': '<script>'}, {'size': 200}, {'color': 'url(https://example.com)'}):
                with self.subTest(icon=invalid), self.assertRaises(ValueError):
                    clean_icon(invalid)
