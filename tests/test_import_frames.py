from tempfile import TemporaryDirectory
from unittest import TestCase

from backgrounds import clean_layers
from backup import make_backup, restore_backup
from importer import from_html
from import_styles import box_appearance, gradient_fill, panel_style
from render import site_files
from responsive import DEVICES, clean_layout, styles
from storage import Store, clean


class ImportFrameTests(TestCase):
    def test_gradient_round_trip_and_nested_padding(self):
        html = ('<section style="background:linear-gradient(to right,#abc 0%,rgb(20,40,60) 34%,#fff 100%);'
                'padding:20px 12px 14px 8px"><div style="padding-block:0px;max-width:980px">'
                '<h1>News</h1></div></section>')
        with TemporaryDirectory() as src, TemporaryDirectory() as dst:
            store = Store(src)
            saved = store.create(from_html(html, ''))
            other = Store(dst)
            restored = restore_backup(make_backup(saved, store.assets), other)
            layout = other.get(restored['id'])['blocks'][1]['layout']
            self.assertEqual(layout, saved['blocks'][1]['layout'])
            for device in DEVICES:
                profile = layout[device]
                self.assertEqual((profile['padding'], profile['padding_inline'], profile['max_width']), (17, 10, 980))
                gradient, = profile['background']
                self.assertEqual((gradient['middle'], gradient['middle_position']), ('#14283c', 34))
            page = site_files(restored, other.assets)['index.html'].decode()
            self.assertIn('linear-gradient(90deg,#aabbcc,#14283c 34%,#ffffff)', page)

    def test_only_supported_gradient_values_are_transferred(self):
        for fill in ('#abc,#fff 95%', 'to nowhere,#abc,#def', '1rad,#abc,#fff', 'transparent,#abc',
                     'var(--accent),#fff', '#000,url(x),#abc', '#000,rgba(1,2,3,.5),#fff',
                     '#def,#000 101%,#fff', '#abc,#def,#fff,#222', '#fff,#abc),url(x'):
            with self.subTest(fill=fill):
                self.assertEqual(gradient_fill('linear-gradient(' + fill + ')'), {})
        self.assertEqual(gradient_fill('linear-gradient(-90deg,#000,#abc)')['gradient_angle'], 270)
        self.assertEqual(box_appearance('padding-block:1.6px 12px;padding-inline:1em 2px'), {'padding': 7})
        for entry in ({'middle': '#fff'}, {'middle': '#abcdef', 'middle_position': 100},
                      {'middle': '#abcdef', 'middle_position': True}, {'middle_position': 40},
                      {'kind': 'solid', 'middle': '#abcdef'}):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                clean_layers([{'kind': 'gradient', **entry}])

    def test_inner_paint_replaces_outer_gradient_but_keeps_parent_spacing_and_anchor(self):
        html = ('<h1>News</h1><a href="#example">More</a>'
                '<section style="background:linear-gradient(#111,#222,#333);padding:24px">'
                '<div id="example" style="background:#eef"><div><h2 style="color:#328;font-weight:900;'
                'font-size:34px;text-align:right">Example</h2><p style="color:#223;font-size:16px;'
                'text-align:left">Details</p></div></div></section>')
        blocks = clean(from_html(html, ''))['blocks']
        text, = [b for b in blocks if b['kind'] == 'text']
        self.assertIn('#block-' + text['id'], ' '.join(b['body'] for b in blocks))
        for device in DEVICES:
            self.assertEqual(text['layout'][device], dict(background_color='#eeeeff', padding=24, padding_inline=24,
                             text_color='#222233', text_size=16, align='left', heading_color='#332288',
                             heading_size=34, heading_weight='900', heading_align='right'))

    def test_panel_bounds_color_and_orientation(self):
        values = {'--studio-panel-edge': 'left', '--studio-panel-size': '42', '--studio-panel-fill': '#123'}
        self.assertEqual(panel_style(values), dict(panel_edge='left', panel_width=42, panel_from='#112233', panel_to='#112233'))
        for key, bad in [('size', '14'), ('size', '76'), ('size', '33.2'), ('edge', 'back'),
                         ('fill', 'url(fake.jpg)'), ('fill', 'linear-gradient(#abc,#fff,#555)')]:
            with self.subTest(key=key, bad=bad):
                self.assertEqual(panel_style({**values, '--studio-panel-' + key: bad}), {})
        for key, value in [('panel_edge', 'end'), ('panel_from', 'url(fake)'), ('panel_height', 59),
                           ('panel_width', 76), ('panel_angle', -1), ('heading_color', '#ffffff;'),
                           ('heading_align', 'unset'), ('heading_font', 'url(fake)'), ('heading_weight', 800),
                           ('heading_spacing', -5), ('heading_line_height', 84)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                clean_layout({'mobile': {key: value}})

    def test_hidden_banner_and_non_banner_do_not_acquire_grid(self):
        for kind, hidden in [('hero', True), ('text', False)]:
            layout = clean_layout({'mobile': dict(panel_edge='top', hidden=hidden)})
            css = styles([dict(id='test', kind=kind, layout=layout)])
            self.assertNotIn('grid-template', css)
            if hidden:
                self.assertIn('display:none', css)

    def test_measured_intro_never_hides_heading_or_breaks_anchor(self):
        for attr in ['', ' id="summary"']:
            html = f'<section><h1>Name</h1><p{attr}>Intro</p></section><a href="#summary">Read</a>'
            key = '1:' + str(html.index('<p'))
            profiles = {d: {'1:9': 'min-height:340px', key: '--studio-intro:1'} for d in DEVICES}
            if not attr:
                profiles['mobile'][key] += ';display:none'
            blocks = clean(from_html(html, '', computed=profiles))['blocks']
            hero, = [b for b in blocks if b['kind'] == 'hero']
            text, = [b for b in blocks if b['kind'] == 'text']
            self.assertEqual(hero['body'], '')
            self.assertNotIn('hidden', hero['layout']['mobile'])
            self.assertEqual(text['body'], 'Intro')
            if attr:
                self.assertIn('#block-' + text['id'], ' '.join(b['body'] for b in blocks))
            else:
                self.assertTrue(text['layout']['mobile']['hidden'])

    def test_hidden_paragraph_kept_apart_from_visible_heading(self):
        blocks = clean(from_html('<h1>Main</h1><h2>Visible</h2><p style="display:none">Hidden</p>', ''))['blocks']
        heading, body = [b for b in blocks if b['kind'] == 'text']
        self.assertFalse(heading.get('layout'))
        self.assertTrue(body['layout']['mobile']['hidden'])

    def test_measured_heading_keeps_preamble_and_splits_shared_container_path(self):
        html = ('<main><div><h2 id="earlier">Earlier</h2><p>Before</p>'
                '<h1 id="main">Main</h1><h2>Later</h2><p>After</p></div></main>'
                '<nav><a href="#main">Back</a><a href="#earlier">Index</a></nav>')
        profiles = {d: {'1:0': 'display:flex;flex-direction:column', '1:6': 'display:grid;grid-template-columns:1fr',
                        '1:' + str(html.index('<h1')): 'min-height:160px;--studio-before:1'} for d in DEVICES}
        with TemporaryDirectory() as root:
            store = Store(root)
            page = store.create(from_html(html, '', computed=profiles))
            header, early, before, hero, nav, later, after = page['blocks']
            self.assertEqual((before['body'], after['body']), ('Before', 'After'))
            self.assertEqual([early['title'], hero['title'], later['title']], ['Earlier', 'Main', 'Later'])
            self.assertEqual(nav['body'], 'Back|#top\nIndex|#block-' + early['id'])
            self.assertEqual(len(early['containers']), 2)
            self.assertFalse(set(early['containers']) & set(later['containers']))
            for before, after in zip(early['containers'], later['containers'], strict=True):
                self.assertEqual(page['container_layout'][before], page['container_layout'][after])
            exported = site_files(store.get(page['id']), store.assets)['index.html'].decode()
            self.assertLess(exported.index('>Earlier<'), exported.index('<h1'))
            self.assertLess(exported.index('<h1'), exported.index('>Later<'))
            self.assertEqual(exported.count('<h1'), 1)

    def test_capped_import_reserves_the_only_heading_and_keeps_legacy_position(self):
        html = ''.join(f'<h2>Item {n}</h2>' for n in range(104)) + '<h1>Late</h1>'
        key = '1:' + str(html.index('<h1'))
        profiles = {d: {key: '--studio-before:1'} for d in DEVICES}
        page = clean(from_html(html, '', computed=profiles))
        self.assertEqual(page['blocks'][-1]['kind'], 'hero')
        self.assertLessEqual(len(page['blocks']), 100)
        self.assertEqual(clean(from_html(html, ''))['blocks'][1]['kind'], 'hero')

    def test_overline_and_primary_action_are_validated_and_preserved(self):
        html = ('<section><p>News &amp; notes</p><h1>Guide</h1><a class="btn" href="javascript:bad">Bad</a>'
                '<a role="button" href="#contact">Send</a><a class="cta" href="https://example.org/">Other</a>'
                '</section><h2 id="contact">Contact</h2>')
        profiles = {}
        for device in DEVICES:
            profile = profiles[device] = {'1:9': '--studio-overline:1;font-size:13px;color:#fff;letter-spacing:2px',
                                          '1:' + str(html.index('<h1')): 'min-height:350px'}
            for value in ('<a class="btn"', '<a role', '<a class="cta"'):
                profile['1:' + str(html.index(value))] = ('--studio-action:1;background-color:#123;color:#fff;'
                    'border-radius:9px;min-height:49px' + (';display:none' if device == 'mobile' else ''))
        report = {}
        page = clean(from_html(html, '', computed=profiles, report=report))
        header, hero, contact, other = page['blocks']
        self.assertEqual(hero['overline'], 'News & notes')
        self.assertEqual((hero['button'], hero['url']), ('Send', '#block-' + contact['id']))
        self.assertEqual((other['kind'], other['button'], report['links']), ('button', 'Other', 2))
        settings = hero['layout']['mobile']
        self.assertTrue(settings['button_hidden'])
        self.assertEqual(settings['overline_size'], 13)
        self.assertEqual(settings['button_radius'], 9)
        self.assertEqual(settings['button_height'], 49)
        self.assertNotIn('javascript:', str(page))
        with TemporaryDirectory() as root, TemporaryDirectory() as copy:
            src, dst = Store(root), Store(copy)
            restored = restore_backup(make_backup(src.create(page), src.assets), dst)
            result = site_files(restored, dst.assets)['index.html'].decode()
            self.assertIn('>News &amp; notes</span>', result)
            self.assertIn('background-color:#112233', result)
        hero['overline'] = 'x' * 161
        with self.assertRaises(ValueError):
            clean(page)

    def test_anchor_on_short_label_prevents_folding_into_heading(self):
        html = '<p id="note">Short</p><h1>Title</h1><a href="#note">Read</a>'
        profiles = {d: {'1:0': '--studio-overline:1', '1:' + str(html.index('<h1')): '--studio-before:1'} for d in DEVICES}
        blocks = clean(from_html(html, '', computed=profiles))['blocks']
        self.assertEqual(blocks[1]['body'], 'Short')
        self.assertNotIn('overline', blocks[2])
        self.assertIn('#block-' + blocks[1]['id'], blocks[3]['body'])

    def test_style_rejections_for_banner_label_and_action(self):
        for key, value in [('overline_size', 9), ('button_radius', -1), ('overline_align', 'justify'),
                           ('button_text_color', 'white'), ('button_hidden', 1), ('overline_hidden', None)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                clean_layout({'mobile': {key: value}})

    def test_preserve_brand_caption_without_overwriting_seo_title(self):
        html = ('<title>Search title</title><header><a class="site-logo" href="/">'
                'Field <span>&amp; Stream</span></a><nav><a href="/one">Menu</a></nav></header><h1>First issue</h1>')
        profiles = {d: {'1:' + str(html.index('<header')): 'min-height:64px',
                        '1:' + str(html.index('<h1')): 'min-height:300px'} for d in DEVICES}
        page = clean(from_html(html, 'https://example.org/', computed=profiles))
        self.assertEqual(page['blocks'][0]['title'], 'Field & Stream')
        self.assertEqual(page['blocks'][1]['title'], 'First issue')
        self.assertEqual(page['title'], 'Search title')

    def test_trailing_header_tagline_has_its_own_text_and_styles(self):
        html = ('<title>SEO</title><header><a class="brand" href="/">Green &amp; Blue'
                '<small>Water &lt;routes&gt;</small></a></header><section><h1>Guide</h1></section>')
        profiles = {d: {'1:' + str(html.index('<header')): 'min-height:71px;--studio-hide-nav:1',
                        '1:' + str(html.index('<a ')): 'font-size:20px;font-weight:800;--studio-brand-inset:20px',
                        '1:' + str(html.index('<small')): 'font-size:11px;color:#123;margin-top:5px;display:block',
                        '1:' + str(html.index('<h1')): '--studio-copy-width:45%;--studio-copy-inset:8%'}
                    for d in DEVICES}
        page = clean(from_html(html, 'https://example.org/', computed=profiles))
        header, lead = page['blocks'][:2]
        self.assertEqual((page['title'], lead['title']), ('SEO', 'Guide'))
        self.assertEqual((header['title'], header['tagline']), ('Green & Blue', 'Water <routes>'))
        settings = header['layout']['mobile']
        self.assertEqual((settings['brand_weight'], settings['brand_size'], settings['padding_inline']), ('800', 20, 20))
        self.assertEqual((settings['tagline_size'], settings['tagline_color'], settings['tagline_gap']), (11, '#112233', 5))
        self.assertTrue(settings['auto_nav_hidden'])
        self.assertEqual(lead['layout']['desktop']['copy_width'], 45)
        with TemporaryDirectory() as src, TemporaryDirectory() as dst:
            a, b = Store(src), Store(dst)
            restored = restore_backup(make_backup(a.create(page), a.assets), b)
            result = site_files(restored, b.assets)['index.html'].decode()
            self.assertIn('<small>Water &lt;routes&gt;</small>', result)
            self.assertIn('width:45%;margin-left:8%', result)
            self.assertIn('nav[data-auto-nav]{display:none}', result)
            self.assertNotIn('data-preview-field', result)

    def test_inline_small_inside_name_is_not_moved_after_the_end(self):
        html = '<header><a rel="home" href="/">News <small>for</small> families</a></header><h1>Stories</h1>'
        data = {d: {'1:0': 'min-height:70px', '1:' + str(html.index('<h1')): 'min-height:270px'} for d in DEVICES}
        header = from_html(html, 'https://example.org/', computed=data)['blocks'][0]
        self.assertEqual(header['title'], 'News for families')
        self.assertNotIn('tagline', header)

    def test_hidden_synthetic_nav_does_not_suppress_real_pages(self):
        from presets import block, project
        header = block('header', 'Title')
        header['layout'] = {'mobile': {'auto_nav_hidden': True}}
        item = project('Example', 'Description', '#332211', '#fffaaa', [header, block('hero', 'Test')])
        item['pages'] = [dict(name='Second', slug='second', lang='en', blocks=[block('hero', 'Second')])]
        with TemporaryDirectory() as directory:
            store = Store(directory)
            output = site_files(store.create(item), store.assets)['index.html'].decode()
            self.assertIn('href="second.html"', output)
            self.assertNotIn('<nav data-auto-nav', output)

    def test_banner_and_brand_fields_reject_unsafe_values(self):
        from import_styles import copy_layout
        for key, value in [('tagline_gap', -3), ('tagline_color', 'var(--attack)'), ('tagline_weight', '900;'),
                           ('button_width', 42), ('button_size', 11), ('brand_size', True), ('copy_width', 101),
                           ('button_wide', 'true'), ('auto_nav_hidden', 0), ('copy_inset', 71)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                clean_layout({'tablet': {key: value}})
        for width in ('71%', '48px', 'calc(100%)', '0%'):
            self.assertEqual(copy_layout({'--studio-copy-width': width, '--studio-copy-inset': '30%'}), {})
        page = from_html('<h1>Test</h1>', '')
        page['blocks'][0]['tagline'] = 'T' * 161
        with self.assertRaises(ValueError):
            clean(page)
