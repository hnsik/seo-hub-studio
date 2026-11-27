from base64 import b64decode
import re
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from import_capture import CAPTURE_POLICY, Captures, snapshot
from responsive import DEVICES
from storage import Store


class CaptureTests(TestCase):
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
