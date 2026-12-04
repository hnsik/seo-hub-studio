from pathlib import Path
import unittest

from presets import presets
from render import mobile_audit, render
from storage import clean

class ResponsiveTests(unittest.TestCase):
    def setUp(self):
        self.project = presets()[0]
        self.assets = Path('web/assets')

    def test_legacy_project_omits_empty_layout(self):
        self.project['blocks'][1]['layout'] = {'mobile': {'hidden': False, 'padding': None, 'align': ''}}
        project = clean(self.project)
        self.assertNotIn('layout', project['blocks'][1])
        self.assertNotIn('containers', project['blocks'][2])

    def test_container_validation_rejects_split_paths_fixed_blocks_and_invalid_ids(self):
        from copy import deepcopy

        outer, inner = 'a' * 32, 'b' * 32
        for paths in ({2: [outer], 4: [outer]}, {2: [outer, inner], 3: [inner]},
                      {1: [outer]}, {2: [outer, outer]}, {2: ['<div>']},
                      {2: [str(number) * 32 for number in range(5)]}):
            with self.subTest(paths=paths):
                project = deepcopy(self.project)
                for index, path in paths.items():
                    project['blocks'][index]['containers'] = path
                with self.assertRaises(ValueError):
                    clean(project)

    def test_container_layout_rejects_invalid_breakpoints_and_untrusted_css(self):
        ident = 'a' * 32
        self.project['blocks'][2]['containers'] = [ident]
        for layout in ({'large': {'mode': 'grid'}}, {'desktop': {'mode': 'grid', 'columns': 5}},
                       {'mobile': {'mode': 'flex', 'direction': 'row;overflow:hidden'}},
                       {'mobile': {'mode': 'grid', 'gap': '4px'}},
                       {'desktop': {'mode': 'flex', 'align': 'stretch;display:none'}}):
            with self.subTest(layout=layout):
                self.project['container_layout'] = {ident: layout}
                with self.assertRaises(ValueError):
                    clean(self.project)
        self.project['container_layout'] = {ident: {'mobile': {'mode': 'flex'}}}
        self.project['blocks'][2].pop('containers')
        self.assertNotIn('container_layout', clean(self.project))

    def test_settings_emit_only_targeted_media_query(self):
        block = self.project['blocks'][1]
        block['layout'] = {'mobile': {'hidden': True, 'padding': 0, 'align': 'center'}}
        project = clean(self.project)
        html, _ = render(project, self.assets)
        self.assertIn('@media (max-width: 599px)', html)
        self.assertNotIn('@media (min-width: 1024px)', html)
        self.assertIn(f'data-block="{block["id"]}"', html)
        self.assertIn('padding-block:0px', html)
        self.assertFalse(mobile_audit(project, self.assets)[0][1])

    def test_untrusted_layout_is_rejected(self):
        for layout in ({'mobile': {'padding': '0;display:none'}}, {'wide': {'hidden': True}},
                       {'mobile': {'align': 'left}body{display:none'}}, {'tablet': {'padding': True}},
                       {'mobile': {'max_width': '280;display:none'}}, {'desktop': {'line_height': 99}},
                       {'tablet': {'text_color': '#123456;display:none'}}, {'mobile': {'font': 'serif;display:none'}},
                       {'desktop': {'shadow': 'url(https://example.com)'}}, {'mobile': {'weight': '900'}},
                       {'mobile': {'crop_ratio': '1 / 1;display:none'}},
                       {'mobile': {'position': 'fixed'}}, {'mobile': {'gradient_angle': 361}},
                       {'tablet': {'gradient_from': 'red;display:none'}},
                       {'mobile': {'link_focus_color': '#00ffaa;outline:none'}}):
            with self.subTest(layout=layout):
                self.project['blocks'][1]['layout'] = layout
                with self.assertRaises(ValueError):
                    clean(self.project)

    def test_theme_style_is_validated_and_applies_to_every_page(self):
        from presets import block

        theme = {'font': 'mono', 'text_color': '#123456', 'link_focus_color': '#abcdef'}
        self.project['pages'] = [{'slug': 'details', 'name': 'Details', 'title': 'Details', 'description': '',
                                  'lang': 'en', 'blocks': [block('hero', 'Details')]}]
        self.project['theme_style'] = theme
        project = clean(self.project)
        for slug in ('', 'details'):
            markup, _ = render(project, self.assets, slug=slug)
            self.assertIn('--site-font:ui-monospace,monospace;--site-text:#123456', markup)
            self.assertIn('.site a[href]:focus-visible{outline:2px solid #abcdef', markup)

        for invalid in ({'font': 'https://example.com'}, {'paragraph_color': '#112233;display:none'}, {'other': True}):
            with self.subTest(invalid=invalid):
                self.project['theme_style'] = invalid
                with self.assertRaises(ValueError):
                    clean(self.project)

    def test_mobile_cta_renders_only_first_eligible_safe_link(self):
        from presets import block
        project = self.project
        hidden = block('mobile_cta', button='Hidden', url='https://example.org/')
        hidden['layout'] = {'mobile': {'hidden': True}}
        project['blocks'].extend([
            hidden, block('mobile_cta', button='Unsafe', url='javascript:void(0)'),
            block('mobile_cta', button='Mobile link', url='https://example.org/'),
            block('mobile_cta', button='Second link', url='https://example.org/'),
        ])
        markup, _ = render(clean(project), self.assets)
        self.assertIn('has-mobile-cta', markup)
        self.assertIn('>Mobile link</span></a>', markup)
        self.assertNotIn('>Unsafe</span>', markup)
        self.assertNotIn('>Hidden</span>', markup)
        self.assertNotIn('>Second link</span>', markup)

    def test_adaptive_media_is_exported_and_restored(self):
        from hashlib import sha256
        from io import BytesIO
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile

        from backup import make_backup, restore_backup
        from render import export
        from storage import Store

        content = (self.assets / 'pickaxe.webp').read_bytes()
        name = sha256(content).hexdigest() + '.webp'
        hero = self.project['blocks'][1]
        hero['layout'] = {
            'mobile': {'image': name, 'crop': 'top', 'crop_ratio': 'square', 'heading_size': 32, 'calm': True},
            'tablet': {'image': 'avia.webp', 'crop_ratio': 'portrait', 'heading_size': 48},
        }
        with TemporaryDirectory() as source, TemporaryDirectory() as destination:
            store = Store(source)
            (store.assets / name).write_bytes(content)
            project = store.create(self.project)
            with ZipFile(BytesIO(export(project, store.assets))) as archive:
                html = archive.read('index.html').decode()
                self.assertEqual(archive.read(f'assets/{name}'), content)
            self.assertIn(f'<source media="(max-width: 599px)" srcset="assets/{name}">', html)
            self.assertIn('font-size:32px', html)
            self.assertIn('object-position:top', html)
            self.assertIn('animation:none;transition:none', html)
            target = Store(destination)
            restored = restore_backup(make_backup(project, store.assets), target)
            self.assertEqual(restored['blocks'][1]['layout'], hero['layout'])
            self.assertEqual((target.assets / name).read_bytes(), content)

    def test_adaptive_image_rejects_non_image_and_invalid_targets(self):
        for index, value in ((0, 'avia.webp'), (1, '../avia.webp'), (1, 'a' * 64 + '.mp4')):
            with self.subTest(index=index, value=value):
                project = presets()[0]
                project['blocks'][index]['layout'] = {'mobile': {'image': value}}
                with self.assertRaises(ValueError):
                    clean(project)


    def test_mobile_budget_uses_mobile_source_instead_of_desktop_image(self):
        from tempfile import TemporaryDirectory

        heavy = 'a' * 64 + '.webp'
        self.project['blocks'][1].update(image=heavy, layout={'mobile': {'image': 'pickaxe.webp'}})
        with TemporaryDirectory() as folder:
            assets = Path(folder)
            (assets / heavy).write_bytes(b'x' * 2_100_000)
            result = dict(mobile_audit(clean(self.project), assets))
            self.assertTrue(result['Общий вес медиа страницы до 2 МБ'])
            self.project['blocks'][1].pop('layout')
            result = dict(mobile_audit(clean(self.project), assets))
            self.assertFalse(result['Общий вес медиа страницы до 2 МБ'])


    def test_sticky_appearance_and_navigation_are_scoped(self):
        from presets import block

        header = self.project['blocks'][0]
        header['layout'] = {'tablet': {'placement': 'center'}}
        cta = block('mobile_cta', button='Mobile CTA', url='https://example.org/')
        cta['layout'] = {'mobile': {'placement': 'right', 'button_height': 68,
                                    'bar_padding': 16, 'bar_opacity': 90, 'bar_max_width': 390, 'button_color': '#aa0033'}}
        self.project['blocks'].append(cta)
        markup, _ = render(clean(self.project), self.assets)
        self.assertIn('justify-content:end', markup)
        self.assertIn('justify-content:center', markup)
        self.assertIn('--mobile-cta-extra:40px', markup)
        self.assertIn('--mobile-cta-opacity:90%', markup)
        self.assertIn('--accent:#aa0033', markup)
        self.assertIn('@media (min-width: 391px) and (max-width: 599px)', markup)
        self.assertIn('padding-block-end:var(--site-safe-bottom)', markup)
        cta['layout']['mobile']['button_color'] = 'red;background:blue'
        with self.assertRaises(ValueError):
            clean(self.project)

    def test_responsive_order_bundles_script_only_when_needed(self):
        from render import site_files

        self.assertNotIn('site-order.js', site_files(clean(self.project), self.assets))
        self.project['blocks'][2]['layout'] = {'mobile': {'order': 1}}
        files = site_files(clean(self.project), self.assets)
        self.assertTrue(files['site-order.js'].is_file())
        self.assertIn(b'<script defer src="site-order.js"></script>', files['index.html'])
        self.assertIn(b'data-content-order="3" data-order-mobile="1"', files['index.html'])


    def test_sticky_scroll_condition_exports_behavior_script(self):
        from presets import block
        from render import site_files

        button = block('mobile_cta', button='Action', url='https://example.org/')
        button['layout'] = {'mobile': {'bar_scroll': 180}}
        self.project['blocks'].append(button)
        files = site_files(clean(self.project), self.assets)
        self.assertIn('site-order.js', files)
        self.assertIn(b'data-show-after="180"', files['index.html'])
        self.assertIn(b'class="mobile_cta cta-await-scroll"', files['index.html'])

    def test_mobile_performance_counts_each_asset_once_and_uses_mobile_variant(self):
        from tempfile import TemporaryDirectory

        from presets import block, project
        from render import mobile_performance

        with TemporaryDirectory() as directory:
            assets = Path(directory)
            mobile, desktop, photo, video, missing = ['a' * 64 + '.webp', 'b' * 64 + '.webp',
                                                       'c' * 64 + '.jpg', 'd' * 64 + '.mp4', 'e' * 64 + '.jpg']
            for name, length in ((mobile, 25), (desktop, 35), (photo, 50), (video, 75)):
                (assets / name).write_bytes(b'x' * length)
            hero = block('hero', 'Hero', image=desktop)
            hero['layout'] = {'mobile': {'image': mobile}}
            hidden = block('image', 'Hidden', image=desktop)
            hidden['layout'] = {'mobile': {'hidden': True}}
            site = project('Performance test', '', '#112233', '#6644aa', [
                hero, block('image', 'Same image', image=mobile),
                block('image', 'Lazy', image=photo), block('video', image=video),
                block('image', image=missing), hidden,
            ])
            report = mobile_performance(clean(site), assets)
            rows = {entry['name']: entry for entry in report['resources']}
            self.assertEqual(report['missing'], [missing])
            self.assertNotIn(desktop, rows)
            self.assertEqual(rows[mobile], dict(name=mobile, bytes=25, group='initial',
                                                blocks=['Hero', 'Same image']))
            self.assertEqual(report['totals']['deferred'], 50)
            self.assertEqual(report['totals']['video'], 75)
            self.assertEqual(report['totals']['initial'], 25 + rows['index.html']['bytes'] + rows['site.css']['bytes'])

    def test_mobile_video_requires_a_video_block_and_a_separate_mp4_source(self):
        from presets import block

        original, alternate = ('a' * 64 + '.mp4', 'b' * 64 + '.mp4')
        clip = block('video', image=original)
        self.project['blocks'] = [clip]
        clip['mobile_video'] = alternate
        self.assertEqual(clean(self.project)['blocks'][0]['mobile_video'], alternate)
        for kind, image, mobile in (('image', original, alternate), ('video', '', alternate),
                                    ('video', original, 'crash.webp'), ('video', original, '../clip.mp4')):
            with self.subTest(kind=kind, image=image, mobile=mobile):
                clip.update(kind=kind, image=image, mobile_video=mobile)
                with self.assertRaises(ValueError):
                    clean(self.project)
