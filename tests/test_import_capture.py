from base64 import b64decode
import re
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from import_capture import CAPTURE_POLICY, Captures, snapshot
from responsive import DEVICES
from storage import Store


class CaptureTests(TestCase):
    def test_many_small_same_origin_stylesheets_keep_order_and_share_download_budget(self):
        from import_capture import snapshot
        urls = [f'{index}.css' for index in range(8)] + ['3.css']
        markup = ''.join(f'<link rel="stylesheet" href="{url}">' for url in urls)
        from base64 import b64encode
        from urllib.parse import urlsplit
        limits = []
        def fetch(url, types, limit, **options):
            self.assertTrue(options['same_origin'])
            limits.append(limit)
            index = urlsplit(url).path[1]
            payload = f'.x{{opacity:.{index}}}'.encode()
            if len(payload) > limit:
                raise ValueError('Response too large')
            return payload, url, 'utf-8'
        with patch('importer.fetch_resource', side_effect=fetch), patch('import_capture.CSS_DOWNLOAD_BUDGET', 100):
            document, _, loaded, skipped = snapshot(markup, 'https://example.org/')
        self.assertEqual((loaded, skipped), (8, 1))
        self.assertEqual(limits, [100, 86, 72, 58, 44, 30, 16, 2])
        links = [fragment.split(b'"')[0] for fragment in document.split(b'data:text/css;base64,')[1:]]
        self.assertEqual(links, [b64encode(f'.x{{opacity:.{index};}}'.encode()) for index in [0, 1, 2, 3, 4, 5, 6, 3]])

    def test_component_preparation_uses_only_the_selected_closed_source_section(self):
        from import_styles import probe_key

        html = ('<head><style>.selection{color:#123456}</style></head><body>\n'
                '<section><h1>Outside</h1></section>\n'
                '    <section class="selection"><h2>Chosen section</h2><p id="details">Selected text.</p>'
                '<a class="button" href="#details">Read more</a>'
                '<form><p>Private form</p></form></section>\n'
                '<aside><h2>Unclosed section</h2></body>')
        captures = Captures()
        token = captures.start({}, html_file=html.encode())
        capture = captures.get(token)
        target = '3:4'
        self.assertIn(target, capture.sections)
        self.assertNotIn('4:0', capture.sections)
        column = html.splitlines()[2].index('<h2>')
        heading = probe_key((3, column))
        profiles = {device: {} for device in DEVICES}
        profiles['mobile'][heading] = 'font-size:24px;color:rgb(32,48,64)'
        request = {'token': token, 'section': target, 'styles': profiles}
        with TemporaryDirectory() as directory:
            store = Store(directory)
            with self.assertRaisesRegex(KeyError, 'Секция|секция'):
                captures.prepare_group(store.assets, dict(request, section='4:0'))
            prepared = captures.prepare_group(store.assets, request)
            group = captures.prepared_group({'token': token, 'draft': prepared['draft']})
        text, button = group['blocks']
        self.assertEqual((text['title'], text['body']), ('Chosen section', 'Selected text.'))
        self.assertEqual(text['layout']['mobile']['heading_size'], 24)
        self.assertEqual(button['url'], '#block-' + text['id'])
        self.assertNotIn('Outside', str(group))
        self.assertNotIn('Private form', str(group))
        self.assertIn('интерактивные', '\n'.join(prepared['report']['warnings']))

    def test_snapshot_keeps_layout_selectors_and_neutralizes_active_html(self):
        markup = '''<html><head><title>Private title marker</title>
          <meta http-equiv="refresh" content="0;url=https://other.example/">
          <link rel="stylesheet" href="/style.css" media="screen">
          <link rel="stylesheet" href="https://other.example/theme.css">
          <style>.heading { color: rgb(64, 80, 92); }</style></head>
          <body><h1 class="heading" id="main" onclick="execute()">Sample</h1>
          <script>execute()</script><iframe src="file:///home/private"></iframe>
          <form action="/send"><p>Secret form marker</p></form>
          <img src="https://other.example/tracking.png" srcset="/alt.png 1x" alt="Visual">
          <a href="javascript:execute()">Read</a></body></html>'''
        css = b'.heading { font-size: 34px; } /* </style><script>hidden</script> */'
        with patch('importer.fetch_resource', return_value=(css, 'https://example.org/style.css', 'utf-8')) as fetch:
            document, locations, loaded, skipped = snapshot(markup, 'https://example.org/reference')
        result = document.decode()
        self.assertEqual((loaded, skipped), (1, 1))
        self.assertEqual(fetch.call_args.args[0], 'https://example.org/style.css')
        self.assertTrue(fetch.call_args.kwargs['same_origin'])
        self.assertIn('class="heading" id="main"', result)
        self.assertIn('<a href="#">Read</a>', result)
        self.assertIn('<img alt="Visual">', result)
        self.assertIn('data-studio-probe=', result)
        self.assertEqual(len(locations), 2)
        styles = b''.join(b64decode(value) for value in re.findall(r'data:text/css;base64,([^"]+)', result))
        self.assertIn(b'font-size: 34px', styles)
        self.assertNotIn(b'</style>', styles)
        for value in ('<script', 'execute()', 'http-equiv', '<iframe', 'file:///', '<form', 'Secret form',
                      'Private title', 'tracking.png', 'srcset'):
            self.assertNotIn(value, result)
        self.assertIn("default-src 'none'", CAPTURE_POLICY)
        self.assertNotIn('allow-scripts', CAPTURE_POLICY)

    def test_invalid_capture_can_be_retried_and_successful_capture_is_single_use(self):
        captures = Captures()
        html = '<h1>Reference project</h1><p>Content.</p>'
        with patch('importer.load_page', return_value=(html, 'https://example.org/', {})):
            token = captures.start({'url': 'https://example.org/'})
        with TemporaryDirectory() as directory:
            store = Store(directory)
            profiles = {device: {} for device in DEVICES}
            with self.assertRaisesRegex(ValueError, 'неизвестный элемент'):
                captures.finish(store, token, dict(profiles, mobile={'not-a-node': 'font-size:20px'}))
            self.assertEqual(len(store.list()), 3)
            result = captures.finish(store, token, profiles)
            self.assertEqual(result['name'], 'Reference project')
            self.assertEqual(result['import_report']['captured_profiles'], 3)
            with self.assertRaisesRegex(ValueError, 'уже импортирован'):
                captures.finish(store, token, profiles)
            self.assertEqual(len(store.list()), 4)
