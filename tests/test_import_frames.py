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
