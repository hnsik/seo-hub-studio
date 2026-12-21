from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from importer import fetch_html, from_html, import_url, resolve_public
from storage import clean

class ImportTests(unittest.TestCase):
    def test_editable_structure_and_seo(self):
        html = """<!doctype html><html lang="en"><head><title>My site</title>
        <meta name="description" content="Original description"><meta name="theme-color" content="#123ABC">
        </head><body><script>hidden()</script><h1>My page</h1>
        <h2>Section</h2><p>A <b>bold</b> paragraph.</p><iframe><p>Embedded</p></iframe></body></html>"""
        page = clean(from_html(html, 'https://example.org/path'))
        self.assertEqual(page['title'], 'My site')
        self.assertEqual(page['lang'], 'en')
        self.assertEqual(page['base'], '')
        self.assertEqual(page['accent'], '#123ABC')
        self.assertEqual([(b['kind'], b['title']) for b in page['blocks']],
                         [('header', 'My page'), ('hero', 'My page'), ('text', 'Section'), ('links', 'Источник')])
        self.assertEqual(page['blocks'][2]['body'], 'A bold paragraph.')

    def test_optional_main_image_is_local_and_preserves_alt(self):
        html = ('<head><meta property="og:image" content="/banner.webp">'
                '<meta property="og:image:alt" content="Banner"></head><h1>Landing</h1>')
        content = (Path(__file__).resolve().parents[1] / 'web/assets/crash.webp').read_bytes()
        with TemporaryDirectory() as folder, patch('importer.fetch_resource', return_value=(content, 'https://example.org/banner.webp', 'utf-8')) as fetch:
            unchanged = from_html(html, 'https://example.org/')
            self.assertEqual(unchanged['blocks'][1]['image'], '')
            fetch.assert_not_called()
            project = from_html(html, 'https://example.org/', Path(folder))
            hero = clean(project)['blocks'][1]
            self.assertEqual(hero['alt'], 'Banner')
            self.assertEqual((Path(folder) / hero['image']).read_bytes(), content)
            self.assertEqual(fetch.call_args.args[0], 'https://example.org/banner.webp')

    def test_reject_local_and_nonstandard_ports(self):
        for address in ('http://127.0.0.1/', 'http://[::1]/', 'https://example.org:8443/',
                        'ftp://example.org/', 'http://192.168.1.20/'):
            with self.subTest(address=address), self.assertRaises(ValueError):
                import_url(address)

    def test_mixed_dns_result_rejected(self):
        with patch('importer.socket.getaddrinfo', return_value=[
            (2, 1, 6, '', ('1.1.1.1', 443)), (2, 1, 6, '', ('10.0.0.1', 443)),
        ]), self.assertRaises(ValueError):
            resolve_public('example.org', 443)

    def test_public_fetch_reports_connection_failures_without_private_details(self):
        import socket
        import ssl
        for failure, message in [(socket.gaierror('private'), 'DNS'), (TimeoutError('private'), 'ожидания'),
                                 (ssl.SSLCertVerificationError('private'), 'сертификат')]:
            with self.subTest(failure=failure), patch('importer.resolve_public', side_effect=failure):
                with self.assertRaisesRegex(ValueError, message) as caught:
                    fetch_html('https://example.org/')
                self.assertIs(caught.exception.__cause__, failure)
                self.assertNotIn('private', str(caught.exception))

    def test_url_redirect_is_revalidated_before_a_new_connection(self):
        connection = Mock()
        connection.getresponse.return_value = Mock(status=302, getheader=Mock(return_value='https://127.0.0.1/page'))
        with (patch('importer.HTTPSConnection', return_value=connection) as open_https,
              patch('importer.socket.getaddrinfo', side_effect=[
                  [(2, 1, 6, '', ('1.1.1.1', 443))], [(2, 1, 6, '', ('127.0.0.1', 443))],
              ]), self.assertRaisesRegex(ValueError, 'публичные IP')):
            fetch_html('https://example.org/')
        open_https.assert_called_once()
        self.assertEqual([call.args[0] for call in connection.sock.settimeout.call_args_list], [15, 5])
        connection.close.assert_called_once()

    def test_url_rejects_wrong_content_type_and_oversized_html(self):
        from importer import MAX_BYTES

        for mime, payload, message in (
            ('text/css', b'', 'неподдерживаемый тип файла'),
            ('text/html; charset=utf-8', b'x' * (MAX_BYTES + 1), 'Размер файла'),
        ):
            with self.subTest(mime=mime):
                connection = Mock()
                connection.getresponse.return_value = Mock(
                    status=200, getheader=Mock(return_value=mime), read1=Mock(side_effect=[payload, b'']))
                with (patch('importer.HTTPSConnection', return_value=connection),
                      patch('importer.resolve_public', return_value='1.1.1.1'),
                      self.assertRaisesRegex(ValueError, message)):
                    fetch_html('https://example.org/')
                connection.close.assert_called_once()

if __name__ == '__main__':
    unittest.main()

class ColorImportTests(unittest.TestCase):
    def test_imports_literal_dark_body_colors_only(self):
        for style, expected in [('background-color: #223344', '#223344'),
                                ('background: url(https://example.org/abc)', '#101827'),
                                ('background: #ffffff', '#101827')]:
            html = f'<html><body style="{style}"><h1>Import</h1></body></html>'
            result = from_html(html, 'https://example.org')
            self.assertEqual(result['background'], expected)

    def test_translates_inline_theme_and_distinct_paragraph_styles(self):
        markup = '''<body style="background-color:#edf; color:rgb(20 30 45); font-family: Test, serif">
          <section style="background:#def"><h1 style="font-size:40px; text-align:center">Imported</h1></section>
          <section style="background:linear-gradient(45deg,#abc,#def); padding:24px; border-radius:12px">
          <h2 style="font-size:28px">Section</h2>
          <p style="font-size:18px; line-height:1.5; letter-spacing:1px">Readable copy.</p>
          <p style="font-weight:bold; background:url(https://example.org/no-fetch)">Another paragraph.</p></section>
          <form><p>Private form example</p></form></body>'''
        report = {}
        with patch('importer.fetch_resource') as fetch:
            page = clean(from_html(markup, '', report=report))
        fetch.assert_not_called()
        self.assertEqual(page['background'], '#eeddff')
        self.assertEqual(page['theme_style'], {'text_color': '#141e2d', 'paragraph_color': '#141e2d', 'font': 'serif'})
        _, hero, section, paragraph = page['blocks']
        self.assertEqual(hero['layout']['desktop']['heading_size'], 40)
        self.assertEqual(hero['layout']['desktop']['background'][0]['color'], '#ddeeff')
        self.assertEqual(section['body'], 'Readable copy.')
        self.assertEqual(section['layout']['tablet'], {
            'text_size': 18, 'heading_size': 28, 'line_height': 150, 'letter_spacing': 1, 'padding': 24,
            'padding_inline': 24, 'border_radius': 12, 'gradient': True, 'gradient_angle': 45,
            'gradient_from': '#aabbcc', 'gradient_to': '#ddeeff',
        })
        self.assertEqual(paragraph['body'], 'Another paragraph.')
        self.assertEqual(paragraph['layout']['mobile']['weight'], '700')
        self.assertEqual(report['styled_blocks'], 3)
        self.assertNotIn('Private form example', str(page))

    def test_rejects_unsupported_styles_and_preserves_important_values(self):
        markup = ('<h1 style="font-size:40px !important; font-size:90px; color:var(--x); '
                  'text-align:center; background-image:url(file:///private)">Page</h1>'
                  '<p style="font-size:9999px; line-height:2em; letter-spacing:-10px">Copy</p>')
        page = clean(from_html(markup, ''))
        self.assertEqual(page['blocks'][1]['layout']['mobile'], {'heading_size': 40, 'align': 'center'})
        self.assertNotIn('layout', page['blocks'][2])

class StructuredImportTests(unittest.TestCase):
    def test_simple_nested_grid_and_flex_become_editable_containers(self):
        markup = ('<h1>Page</h1><section style="display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:16px">'
                  '<article><h2>First card</h2><p>Alpha</p></article>'
                  '<div style="display:flex; flex-direction:row; gap:8px; align-items:center">'
                  '<div><h2>Second card</h2><p>Beta</p></div><div><h2>Third card</h2><p>Gamma</p></div></div>'
                  '<article><p>Last card</p></article></section><p>Outside</p>')
        report = {}
        page = clean(from_html(markup, '', report=report))
        first, second, third, fourth, outside = page['blocks'][2:]
        grid = first['containers'][0]
        flex = second['containers'][1]
        self.assertEqual(first['body'], 'Alpha')
        self.assertEqual(second['containers'], [grid, flex])
        self.assertEqual(third['containers'], [grid, flex])
        self.assertEqual(fourth['containers'], [grid])
        self.assertNotIn('containers', outside)
        self.assertEqual(report['containers'], 2)
        self.assertEqual(page['container_layout'][grid]['mobile']['columns'], 1)
        self.assertEqual(page['container_layout'][grid]['desktop'], dict(mode='grid', gap=16, align='stretch', columns=3))
        self.assertEqual(page['container_layout'][flex]['mobile']['direction'], 'column')
        self.assertEqual(page['container_layout'][flex]['desktop'], dict(mode='flex', gap=8, align='center', direction='row'))

    def test_lists_quotes_and_public_links_remain_editable(self):
        markup = """<h1>Guide</h1><ol><li>First</li><li>Next</li></ol>
        <ul><li>Option</li></ul><blockquote>Original quote</blockquote>
        <p><a href="/rules">Official <b>rules</b></a>
        <a href="javascript:alert(1)">Discard</a><a href="#local">Local only</a></p>"""
        page = clean(from_html(markup, 'https://example.org/guide'))
        contents = {entry['kind']: entry['body'] for entry in page['blocks'] if entry['title'] != 'Источник'}
        self.assertEqual(contents['steps'], 'First\nNext')
        self.assertEqual(contents['checklist'], 'Option')
        self.assertEqual(contents['quote'], 'Original quote')
        self.assertEqual(contents['links'], 'Official rules|https://example.org/rules')

    def test_details_become_editable_accordion(self):
        markup = ('<h1>Guide</h1><details><summary>Rules <b>FAQ</b></summary>'
                  '<p>Read <b>the rules</b>.</p><script>ignore()</script><p>Play safely.</p></details>'
                  '<details><summary>Another question</summary>Another answer</details><p>End.</p>')
        blocks = clean(from_html(markup, 'https://example.org/guide'))['blocks']
        self.assertEqual(blocks[2]['kind'], 'accordion')
        self.assertEqual(blocks[2]['body'], 'Rules FAQ|Read the rules. Play safely.\nAnother question|Another answer')
        self.assertEqual(blocks[3]['body'], 'End.')


    def test_ignores_stray_head_inside_body(self):
        markup = ('<html><head><title>Original</title></head><body><head><title>Duplicate</title>'
                  '<script>discard()</script><h1>Heading</h1><p>Visible text.</p></body></html>')
        result = clean(from_html(markup, 'https://example.org/'))
        self.assertEqual(result['title'], 'Original')
        self.assertEqual(result['blocks'][1]['title'], 'Heading')
        self.assertEqual(result['blocks'][2]['body'], 'Visible text.')

    def test_imports_rectangular_table_and_keeps_literal_separator(self):
        markup = ('<h1>Guide</h1><table><tr><th>Item<th>Value<tr><td>A | B<td><strong>4</strong>'
                  '</table><p>After table</p><table><tr><td>Plain<td>Text</table>')
        blocks = clean(from_html(markup, 'https://example.org/'))['blocks']
        self.assertEqual(blocks[2]['kind'], 'data_table')
        self.assertEqual(blocks[2]['body'], 'Item|Value\n"A | B"|4')
        self.assertEqual(blocks[3]['body'], 'After table')
        self.assertEqual(blocks[4]['kind'], 'data_table_plain')

    def test_merged_and_mixed_table_cells_import_as_static_markup(self):
        markup = ('<h1>Page</h1><table><tr><th colspan="2" onclick="skip()">A &amp; B</th></tr>'
                  '<tr><th scope="row" rowspan="2">C</th><td>D<script>skip()</script></td></tr>'
                  '<tr><td colspan="-1">E</td></tr></table><p>After</p>')
        blocks = clean(from_html(markup, 'https://example.org/'))['blocks']
        self.assertEqual(blocks[2]['kind'], 'custom_html')
        self.assertIn('<th colspan="2">A &amp; B</th>', blocks[2]['body'])
        self.assertIn('<th rowspan="2" scope="row">C</th><td>D</td>', blocks[2]['body'])
        self.assertIn('<td>E</td>', blocks[2]['body'])
        self.assertNotIn('skip', blocks[2]['body'])
        self.assertEqual(blocks[3]['body'], 'After')


class GalleryImportTests(unittest.TestCase):
    def test_srcset_uses_width_and_density_and_rejects_unsupported_candidates(self):
        from import_media import picture_image

        image = picture_image('https://example.org/page', {'src': '/fallback.png', 'srcset':
                              'data:image/png;base64,UNTRUSTED 200w, /small.png 390w, /large.png 1200w'}, ())
        self.assertEqual(image.url, 'https://example.org/large.png')
        self.assertEqual(image.variants, {'mobile': 'https://example.org/small.png'})
        image = picture_image('https://example.org/page', {'src': '/one.png',
                              'srcset': '/retina.png 2x'}, ())
        self.assertEqual(image.url, 'https://example.org/one.png')
        self.assertFalse(image.variants)
        image = picture_image('https://example.org/page', {'src': '/base.png'}, (
            ('(orientation: portrait)', 'image/png', '/orientation.png'),
            ('(max-width: 599px)', 'image/svg+xml', '/unsafe.svg'),
            ('screen and (min-width: 600px) and (max-width: 1023px)', 'image/png', '/tablet.png'),
        ))
        self.assertEqual(image.variants, {'tablet': 'https://example.org/tablet.png'})

    def test_picture_falls_back_to_imported_avif_when_desktop_download_fails(self):
        from io import BytesIO
        from PIL import Image as Raster

        output = BytesIO()
        Raster.new('RGB', (12, 8), '#224466').save(output, 'AVIF')
        payload = output.getvalue()
        markup = ('<h1>Page</h1><picture><source media="(max-width:599px)" type="image/avif" '
                  'srcset="/phone.avif"><img src="/missing.webp" alt="Original photo"></picture>')
        report = {}
        with TemporaryDirectory() as directory, patch('importer.fetch_resource', side_effect=[
            ValueError('Missing'), (payload, 'https://example.org/phone.avif', 'utf-8'),
        ]) as fetch:
            assets = Path(directory)
            page = clean(from_html(markup, 'https://example.org/', assets, report=report))
            hero = page['blocks'][1]
            self.assertTrue(hero['image'].endswith('.avif'))
            self.assertEqual((assets / hero['image']).read_bytes(), payload)
            self.assertEqual(hero['alt'], 'Original photo')
            self.assertNotIn('layout', hero)
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(report['images'], 1)
            self.assertTrue(any('не удалось загрузить' in warning for warning in report['warnings']))

    def test_gallery_deduplicates_content_and_skips_failed_resources(self):
        html = ('<meta property="og:image" content="/first.webp"><h1>Gallery</h1>'
                '<img src="/copy.webp"><img src="/missing.webp">'
                '<img src="/second.webp" alt="Second&#10; image"><img src="/third.webp">')
        fixtures = Path(__file__).resolve().parents[1] / 'web/assets'

        def fetch(url, *_args, **_kwargs):
            filename = {'first': 'avia', 'copy': 'avia', 'second': 'crash', 'third': 'pickaxe'}.get(
                url.rsplit('/', 1)[-1].removesuffix('.webp'))
            if not filename:
                raise ValueError('Unavailable image.')
            return (fixtures / (filename + '.webp')).read_bytes(), url, 'utf-8'

        with TemporaryDirectory() as directory, patch('importer.fetch_resource', side_effect=fetch) as request:
            assets = Path(directory)
            page = clean(from_html(html, 'https://example.org/', assets, include_gallery=True))
            gallery = next(block for block in page['blocks'] if block['kind'] == 'gallery')
            rows = gallery['body'].splitlines()
            self.assertEqual(len(rows), 2)
            self.assertTrue(rows[0].endswith('|Second image'))
            self.assertEqual(len(list(assets.iterdir())), 3)
            self.assertEqual(request.call_count, 5)


    def test_headings_captions_and_dividers_keep_document_order(self):
        markup = ('<h1>Page</h1><h5>Small heading</h5><figure><img src="cover.webp">'
                  '<figcaption>Visible <em>caption</em></figcaption></figure><hr />'
                  '<h6>Final heading</h6><p>Final paragraph.</p>')
        page = clean(from_html(markup, 'https://example.org/'))
        first, divider, last = page['blocks'][2:5]
        self.assertEqual((first['title'], first['body']), ('Small heading', 'Visible caption'))
        self.assertEqual(divider['kind'], 'divider')
        self.assertEqual((last['title'], last['body']), ('Final heading', 'Final paragraph.'))
        with self.assertRaises(ValueError):
            from_html('<hr><hr>', 'https://example.org/')


    def test_report_groups_unsupported_html_and_complex_tables(self):
        markup = ('<html lang="en"><link rel="stylesheet" href="/theme.css"><h1>Page</h1>'
                  '<script>hidden()</script><iframe src="/widget"></iframe>'
                  '<table><tr><td>Outer<table><tr><td>Inner</td></tr></table></td></tr></table>')
        report = {}
        page = clean(from_html(markup, 'https://example.org/', report=report))
        self.assertEqual(report['blocks'], len(page['blocks']))
        self.assertEqual(len(report['warnings']), 3)
        self.assertTrue(any('CSS' in warning for warning in report['warnings']))
        self.assertTrue(any('Скрипты' in warning for warning in report['warnings']))
        self.assertTrue(any('таблицы' in warning for warning in report['warnings']))
        self.assertNotIn('/widget', str(report))

    def test_navigation_keeps_links_to_imported_headings(self):
        from render import render

        markup = (
            '<nav><ul><li><a href="#home">Home</a></li>'
            '<li><a href="#%D1%86%D0%B5%D0%BB%D1%8C">Jump</a></li>'
            '<li><a href="#missing">Missing</a></li></ul></nav>'
            '<h1 id="home">Site</h1><h2 id="цель">Target section</h2>'
            '<p><a href="/test#цель">Duplicate</a><a href="/other#missing">External</a></p>'
        )
        report = {}
        page = clean(from_html(markup, 'https://example.org/test', report=report))
        navigation, section = (next(item for item in page['blocks'] if item['kind'] == kind)
                               for kind in ('navigation', 'text'))
        destination = 'block-' + section['id']
        self.assertEqual(navigation['body'], f'Home|#top\nJump|#{destination}')
        self.assertEqual(section['title'], 'Target section')
        self.assertEqual(report['links'], 3)
        self.assertTrue(any('ссылки на разделы' in warning for warning in report['warnings']))
        html, _ = render(page, Path('web/assets'))
        self.assertIn(f'href="#{destination}">Jump</a>', html)
        self.assertIn(f'id="{destination}">Target section</h2>', html)
        self.assertNotIn('>Missing</a>', html)

    def test_sections_and_articles_link_to_their_first_heading(self):
        markup = ('<nav><a href="#article">Article</a><a href="#intro">Intro</a>'
                  '<a href="#later">Later</a></nav><h1>Page</h1>'
                  '<article id="article"><section id="intro"><h2>First</h2></section>'
                  '<section id="later"><h3>Second</h3></section></article>')
        page = clean(from_html(markup, ''))
        nav = next(item for item in page['blocks'] if item['kind'] == 'navigation')
        sections = {item['title']: item['id'] for item in page['blocks'] if item['kind'] == 'text'}
        # The article and its first section point to the same heading, so the first link wins.
        self.assertEqual(nav['body'], f'Article|#block-{sections["First"]}\nLater|#block-{sections["Second"]}')

    def test_untitled_sections_and_paragraphs_keep_distinct_targets(self):
        from render import render

        markup = ('<nav><a href="#first">One</a><a href="#second">Two</a>'
                  '<a href="#direct">Three</a><a href="#with-title">Four</a></nav><h1>Page</h1>'
                  '<section id="first"><p>First body.</p></section>'
                  '<article id="second"><p>Second body.</p></article>'
                  '<p id="direct">Third body.</p>'
                  '<section id="with-title"><p>Introduction.</p><h2>Preferred heading</h2></section>')
        page = clean(from_html(markup, ''))
        navigation = next(item for item in page['blocks'] if item['kind'] == 'navigation')
        contents = {item['body'] or item['title']: item['id'] for item in page['blocks'] if item['kind'] == 'text'}
        expected_links = [f'{label}|#block-{contents[value]}' for label, value in (
            ('One', 'First body.'), ('Two', 'Second body.'), ('Three', 'Third body.'), ('Four', 'Preferred heading'),
        )]
        self.assertEqual(navigation['body'].splitlines(), expected_links)
        html, _ = render(page, Path('web/assets'))
        self.assertIn('id="about"', html)
        for row in expected_links:
            label, href = row.split('|')
            self.assertEqual(html.count(f'id="{href[1:]}"'), 1)
            self.assertIn(f'href="{href}">{label}</a>', html)

    def test_action_links_become_editable_buttons(self):
        from render import render

        markup = ('<h1>Page</h1><nav><a href="#target">Menu</a></nav>'
                  '<h2 id="target">Target</h2><p>Information.</p>'
                  '<p><a class="btn btn-primary" href="#target">Jump</a></p>'
                  '<a role="button" href="/join" aria-label="Join"><span></span></a>'
                  '<a class="cta" href="javascript:void(0)">Unsupported</a>'
                  '<button type="submit">Submit</button>')
        report = {}
        page = clean(from_html(markup, 'https://example.org/page', report=report))
        group = next(item for item in page['blocks'] if item['kind'] == 'button_group')
        text = next(item for item in page['blocks'] if item['kind'] == 'text')
        self.assertEqual(text['body'], 'Information.')
        target = '#block-' + text['id']
        self.assertEqual(group['body'], f'Jump|{target}\nJoin|https://example.org/join')
        self.assertEqual(report['links'], 3)
        self.assertTrue(any('кнопки пропущены' in warning for warning in report['warnings']))
        html, _ = render(page, Path('web/assets'))
        self.assertIn(f'class="cta" href="{target}">Jump</a>', html)
        self.assertNotIn('Unsupported', html)

    def test_one_action_uses_single_button_block(self):
        markup = '<h1>Page</h1><a class="button" href="https://example.org/start">Start</a>'
        page = clean(from_html(markup, ''))
        button = next(item for item in page['blocks'] if item['kind'] == 'button')
        self.assertEqual((button['button'], button['url']), ('Start', 'https://example.org/start'))

    def test_social_metadata_import_prefers_open_graph_and_keeps_canonical_unset(self):
        markup = ('<title>SEO title</title><meta property="og:title" content="Social &amp; title">'
                  '<meta name="twitter:title" content="Fallback title">'
                  '<meta name="twitter:description" content="Social description">'
                  '<meta property="og:image" content="/card.webp">'
                  '<link rel="canonical" href="https://example.org/old"><h1>Page</h1>')
        report = {}
        with patch('importer.fetch_resource') as fetch:
            result = clean(from_html(markup, 'https://example.org/old', report=report))
        fetch.assert_not_called()
        self.assertEqual(result['title'], 'SEO title')
        self.assertEqual(result['social_title'], 'Social & title')
        self.assertEqual(result['social_description'], 'Social description')
        self.assertNotIn('social_image', result)
        self.assertEqual(result['base'], '')
        self.assertTrue(any('canonical' in warning for warning in report['warnings']))

    def test_social_image_uses_downloaded_twitter_fallback(self):
        from render import render

        markup = ('<meta property="og:image" content="/unavailable.webp">'
                  '<meta name="twitter:image" content="/card.webp">'
                  '<meta name="twitter:image:alt" content="Social image"><h1>Page</h1>')
        payload = (Path(__file__).resolve().parents[1] / 'web/assets/avia.webp').read_bytes()
        with TemporaryDirectory() as directory, patch('importer.fetch_resource', side_effect=[
            ValueError('Unavailable'), (payload, 'https://example.org/card.webp', 'utf-8'),
        ]):
            assets = Path(directory)
            result = clean(from_html(markup, 'https://example.org/page', assets))
            self.assertEqual(result['social_image'], result['blocks'][1]['image'])
            self.assertEqual(result['social_alt'], 'Social image')
            result['base'] = 'https://new.example/'
            html, _ = render(result, assets)
            self.assertIn('property="og:image" content="https://new.example/assets/' + result['social_image'], html)
            self.assertNotIn('https://example.org/card.webp', html)

    def test_seo_fallbacks_and_noindex_from_html(self):
        markup = ('<meta property="og:title" content="Social title">'
                  '<meta name="twitter:description" content="Fallback description">'
                  '<meta name="description" content="  "><meta name="googlebot" content="none">'
                  '<h1>Visible title</h1>')
        report = {}
        result = clean(from_html(markup, '', report=report))
        self.assertEqual(result['title'], 'Social title')
        self.assertEqual(result['description'], 'Fallback description')
        self.assertEqual(result['blocks'][1]['title'], 'Visible title')
        self.assertTrue(any('запрет индексации' in warning for warning in report['warnings']))
        self.assertEqual(result['base'], '')

    def test_url_import_reports_x_robots_and_prefers_secure_card_image(self):
        html = ('<meta property="og:image" content="http://example.org/card.webp">'
                '<meta property="og:image:secure_url" content="https://example.org/card.webp">'
                '<h1>Page</h1>')
        sample = (Path(__file__).resolve().parents[1] / 'web/assets/avia.webp').read_bytes()
        calls = []

        def fetch(address, types, limit, *, observation=None, **kwargs):
            calls.append(address)
            if observation is not None:
                observation['robots'] = 'googlebot: noindex, nofollow'
                return html.encode(), address, 'utf-8'
            return sample, address, 'utf-8'

        report = {}
        with TemporaryDirectory() as directory, patch('importer.fetch_resource', side_effect=fetch):
            result = clean(import_url('https://example.org/page', Path(directory), report=report))
        self.assertEqual(calls, ['https://example.org/page', 'https://example.org/card.webp'])
        self.assertTrue(result['social_image'])
        self.assertEqual(report['links'], 0)
        self.assertTrue(any('запрет индексации' in warning for warning in report['warnings']))

    def test_language_priority_normalization_and_report(self):
        from render import render

        meta = '<meta http-equiv="content-language" content="pt_BR"><meta property="og:locale" content="en_US">'
        page = clean(from_html('<html lang="AZ_arab_IR">' + meta + '<h1>Page</h1>', '',
                               header_language='de-DE'))
        self.assertEqual(page['lang'], 'az-Arab-IR')
        html, _ = render(page, Path('web/assets'))
        self.assertIn('<html lang="az-Arab-IR" dir="rtl">', html)
        with_xml = clean(from_html('<html lang="invalid" xml:lang="FR-ca">' + meta + '<h1>Page</h1>', ''))
        self.assertEqual(with_xml['lang'], 'fr-CA')
        with_meta = clean(from_html(meta + '<h1>Page</h1>', '', header_language='de-DE'))
        self.assertEqual(with_meta['lang'], 'pt-BR')
        report = {}
        without_language = clean(from_html('<h1>Page</h1>', '', report=report, header_language='en, de'))
        self.assertEqual(without_language['lang'], 'ru')
        self.assertTrue(any('Язык источника' in warning for warning in report['warnings']))

    def test_http_language_precedes_locale_unless_ambiguous(self):
        html = '<meta property="og:locale" content="en_GB"><h1>Page</h1>'

        def fetch(address, *, observation):
            observation['language'] = 'he-IL'
            return html, address

        with patch('importer.fetch_html', side_effect=fetch):
            result = clean(import_url('https://example.org/'))
        self.assertEqual(result['lang'], 'he-IL')
        fallback = clean(from_html(html, '', header_language='he-IL, fr'))
        self.assertEqual(fallback['lang'], 'en-GB')
