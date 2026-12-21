from hashlib import sha256
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from io import BytesIO
import unittest

from backup import make_backup, restore_backup
from block_catalog import VARIANTS
from block_markup import code_fragment
from link_manager import listing
from pages import change_page
from presets import TYPES, block, project
from render import WEB, audit, export, render
from site_audit import check_site
from storage import Store


class BlockCatalogTests(unittest.TestCase):
    def test_code_fragment_reports_errors_and_excludes_active_markup(self):
        result = code_fragment('<button id="open" onclick="discard()">Test</button><script>discard()</script><p>')
        self.assertIn('<button id="open" type="button">Test</button>', result['html'])
        self.assertNotIn('discard', result['html'])
        self.assertEqual(result['warnings'], ['Тег <script> исключается из фрагмента.'])
        self.assertEqual(result['errors'], ['Закройте теги p.'])

    def test_custom_code_survives_backup_and_rollback_but_export_has_no_script(self):
        with TemporaryDirectory() as folder:
            store = Store(folder)
            original = store.create(project('Code', '', '#010101', '#ffffff', [
                block('custom_html', 'Fragment', '<p>Before</p>'),
            ]))
            custom = store.get(original['id'])
            custom['blocks'][0].update(body='<p class="sample" id="message">After</p>', code={
                'css': '.sample{color:blue} /* </style><script>BAD</script> */',
                'js': 'document.querySelector("#message").textContent = "ONLY IN PREVIEW";',
            })
            saved = store.save(custom['id'], custom, original['revision'])
            copy = restore_backup(make_backup(saved, store.assets), store)
            self.assertEqual(copy['blocks'][0]['code'], saved['blocks'][0]['code'])
            with ZipFile(BytesIO(export(saved, store.assets))) as archive:
                html = archive.read('index.html').decode()
            self.assertIn('sandbox=""', html)
            self.assertIn('class=&quot;sample&quot;', html)
            self.assertIn('.sample{color:blue}', html)
            self.assertIn(r'\3c /style', html)
            self.assertNotIn('ONLY IN PREVIEW', html)
            restored = store.restore(saved['id'], original['revision'], saved['revision'])
            self.assertEqual(restored['blocks'], original['blocks'])

    def test_required_catalog_and_extra_variants_survive_save_and_export(self):
        # The required entries follow the order in §20 of FINAL V2.0.
        required = (
            'header', 'sticky_header', 'mobile_header', 'navigation', 'language_selector',
            'hero', 'fullscreen_hero', 'split_hero', 'image_banner', 'video_banner',
            'text', 'rich_text', 'image', 'gallery', 'video', 'demo', 'button', 'button_group',
            'feature_card', 'feature_grid', 'icon_card', 'info_card', 'statistics', 'facts',
            'comparison', 'pros_cons', 'steps', 'timeline', 'accordion', 'faq', 'tabs',
            'carousel', 'breadcrumbs', 'contents', 'related_articles', 'article_card', 'article_grid',
            'author', 'sources', 'last_updated', 'warning', 'age_restriction', 'responsible_gaming',
            'affiliate_disclosure', 'contact', 'footer', 'legal_links', 'divider', 'spacer', 'custom_html',
        )
        with TemporaryDirectory() as folder:
            store = Store(folder)
            self.assertEqual(len(set(required)), 50)
            self.assertLessEqual(set(required), set(TYPES))
            blocks = [block(kind, label, 'Sample content') for kind, label in TYPES.items()]
            ident = store.create(project('Catalog', 'Description', '#000000', '#ffffff', blocks))['id']
            saved = store.get(ident)
            self.assertEqual(saved['blocks'], blocks)
            with ZipFile(BytesIO(export(saved, store.assets))) as archive:
                html = archive.read('index.html').decode()
            for item in blocks:
                if item['kind'] in required or item['kind'] in VARIANTS:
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


    def test_image_comparison_keeps_two_described_images_through_export(self):
        with TemporaryDirectory() as folder:
            store = Store(folder)
            content = (WEB / 'assets' / 'avia.webp').read_bytes()
            name = sha256(content).hexdigest() + '.webp'
            (store.assets / name).write_bytes(content)
            comparison = block('image_comparison', 'Compare',
                               f'{name}|Before < edit\ncrash.webp|After\npickaxe.webp|Extra')
            site = store.create(project('Site', 'Description', '#000000', '#ffffff', [comparison]))
            with TemporaryDirectory() as destination:
                target = Store(destination)
                restored = restore_backup(make_backup(site, store.assets), target)
                self.assertEqual(restored['blocks'][0], comparison)
                with ZipFile(BytesIO(export(restored, target.assets))) as archive:
                    html = archive.read('index.html').decode()
                    self.assertIn('assets/' + name, archive.namelist())
                    self.assertIn('assets/crash.webp', archive.namelist())
                    self.assertNotIn('assets/pickaxe.webp', archive.namelist())
                self.assertIn('alt="Before &lt; edit"', html)
                self.assertIn('<figcaption>After</figcaption>', html)
                self.assertNotIn('Extra', html)

    def test_background_components_preserve_content_and_package_local_video(self):
        with TemporaryDirectory() as folder:
            store = Store(folder)
            name = 'a' * 64 + '.mp4'
            (store.assets / name).write_bytes(b'fixture')
            video = block('background_video', 'Video', 'Caption', image=name)
            animation = block('animated_background', 'Gradient', 'Text')
            animation['layout'] = {'mobile': {'calm': True}}
            particles = block('particle_layer', 'Particles', '<caption>')
            site = store.create(project('Backgrounds', 'Description', '#000000', '#ffffff',
                                        [video, animation, particles]))
            saved = store.get(site['id'])
            self.assertEqual(saved['blocks'], [video, animation, particles])
            with ZipFile(BytesIO(export(saved, store.assets))) as archive:
                html = archive.read('index.html').decode()
                self.assertIn('assets/' + name, archive.namelist())
                self.assertIn('prefers-reduced-motion:no-preference', archive.read('site.css').decode())
            self.assertIn(f'<video controls muted playsinline preload="none" src="assets/{name}">', html)
            self.assertIn('class="background-copy"><h2>Video</h2><p>Caption</p>', html)
            self.assertIn(f'.motion [data-block="{animation["id"]}"]::before', html)
            self.assertIn('<h2>Particles</h2><p>&lt;caption&gt;</p>', html)

    def test_page_copy_retargets_authored_section_links(self):
        with TemporaryDirectory() as folder:
            store = Store(folder)
            heading = block('rich_text', 'Chapter', 'Text')
            target = '#block-' + heading['id']
            site = store.create(project('Site', 'Description', '#000000', '#ffffff', [
                heading, block('button_group', 'Links', 'Jump| ' + target + '\n'),
                block('button', button='Jump', url=target),
            ]))
            copied = change_page(store, {'id': site['id'], 'revision': site['revision'],
                                        'action': 'duplicate', 'slug': 'copy', 'name': 'Copy'})
            original, new = copied['blocks'], copied['pages'][0]['blocks']
            new_target = '#block-' + new[0]['id']
            self.assertEqual(original[2]['url'], target)
            self.assertEqual(new[1]['body'], 'Jump| ' + new_target + '\n')
            self.assertEqual(new[2]['url'], new_target)
            html, _ = render(copied, store.assets, slug='copy')
            self.assertEqual(html.count('href="' + new_target + '"'), 2)

    def test_static_html_and_rich_text_export(self):
        from html.parser import HTMLParser

        class FrameSource(HTMLParser):
            def handle_starttag(self, tag, attrs):
                if tag == 'iframe':
                    self.frame = dict(attrs)

        with TemporaryDirectory() as folder:
            store = Store(folder)
            site = store.create(project('Site', 'Description', '#000000', '#ffffff', [
                block('custom_html', 'Fragment', '<p class="leave-out"><strong>Hello</strong></p>'
                      '<table><tr><th colspan="2" scope="row" onclick="bad()">Label</th></tr></table>'
                      '<script>unwanted()</script><img src="https://example.org/image.png">'),
                block('rich_text', 'Rich', '**bold** and *italic* and `<example>`'),
                block('data_table', 'Table', 'Metric|Value\n"A | B"|<tag>'),
            ]))
            with ZipFile(BytesIO(export(site, store.assets))) as archive:
                html = archive.read('index.html').decode()
            parser = FrameSource()
            parser.feed(html)
            self.assertEqual(parser.frame['sandbox'], '')
            source = parser.frame['srcdoc']
            self.assertIn('<strong>Hello</strong>', source)
            self.assertIn("default-src 'none'", source)
            self.assertIn('<th colspan="2" scope="row">Label</th>', source)
            self.assertNotIn('onclick', source)
            self.assertNotIn('leave-out', source)
            self.assertNotIn('unwanted()', source)
            self.assertNotIn('example.org', source)
            self.assertIn('<strong>bold</strong> and <em>italic</em> and <code>&lt;example&gt;</code>', html)
            self.assertIn('<th scope="col">Metric</th>', html)
            self.assertIn('<td>A | B</td><td>&lt;tag&gt;</td>', html)
