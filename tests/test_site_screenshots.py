from base64 import b64encode
from contextlib import nullcontext
from http.client import HTTPConnection
from io import BytesIO
import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from PIL import Image

from site_screenshots import BrowserSession, Resource, external_environment, pixel_difference, snapshot_origin


class ScreenshotTests(TestCase):
    def test_embedded_capture_retries_only_missing_images_after_disconnect(self):
        from site_screenshots import CaptureDisconnected, embedded_pair

        first, fresh = Mock(), Mock()
        first.photograph_embedded.side_effect = ['original PNG', CaptureDisconnected('connection lost')]
        fresh.photograph_embedded.return_value = 'rebuilt PNG'
        with patch('site_screenshots.snapshot_session', side_effect=[nullcontext(first), nullcontext(fresh)]) as sessions:
            result = embedded_pair('chrome', ['original', 'rebuilt'], 390, 844)
        self.assertEqual(result, ['original PNG', 'rebuilt PNG'])
        self.assertEqual([call.kwargs['software'] for call in sessions.call_args_list], [False, True])
        fresh.photograph_embedded.assert_called_once_with('rebuilt', 390, 844, direct=True)

    def test_direct_retry_retains_offline_policy_and_complete_large_document(self):
        from site_screenshots import EMBEDDED_POLICY
        from html import escape

        session = BrowserSession(Mock())
        session.call = Mock(side_effect=[{'frameTree': {'frame': {'id': 'main'}}}, {},
                                         {'executionContextId': 3}, {}])
        session.capture_when_ready = Mock(return_value='PNG')
        content = '<p>' + 'Я' * 70000 + '</p>'
        self.assertEqual(session.photograph_embedded(content, 390, 844, direct=True), 'PNG')
        request = session.call.call_args
        self.assertEqual(request.args, ('Runtime.callFunctionOn',))
        self.assertEqual(request.kwargs['executionContextId'], 3)
        document = request.kwargs['arguments'][0]['value']
        self.assertIn(escape(EMBEDDED_POLICY, quote=True), session.call.call_args_list[1].kwargs['html'])
        self.assertIn(escape(EMBEDDED_POLICY, quote=True), document)
        self.assertTrue(document.endswith(content))

    def test_repeated_disconnect_reports_document_and_limits_retries(self):
        from site_screenshots import CaptureDisconnected, embedded_pair

        browser = Mock()
        browser.photograph_embedded.side_effect = CaptureDisconnected('code 1006')
        with patch('site_screenshots.snapshot_session', return_value=nullcontext(browser)) as sessions:
            with self.assertRaisesRegex(ValueError, 'исходной.*1006'):
                embedded_pair('chrome', ['original', 'rebuilt'], 768, 1024)
        self.assertEqual(sessions.call_count, 2)

    def test_external_browser_receives_a_path_without_packaged_libraries(self):
        bundle = str(Path.cwd() / 'Studio' / '_internal')
        browser = str(Path.cwd() / 'Browser')
        unrelated = bundle + '-unrelated'
        original = os.pathsep.join((f'"{bundle}"', str(Path(bundle) / 'PySide6'), browser, unrelated))
        with patch.dict(os.environ, PATH=original, STUDIO_CAPTURE_CHROMIUM='custom-browser'):
            isolated = external_environment(bundle)
            self.assertEqual(isolated['PATH'], os.pathsep.join((browser, unrelated)))
            self.assertEqual(isolated['STUDIO_CAPTURE_CHROMIUM'], 'custom-browser')
            self.assertEqual(os.environ['PATH'], original)

    def test_capture_waits_for_new_document_instead_of_previous_page(self):
        origin = 'http://127.0.0.1:12345'
        session = BrowserSession(Mock())
        session.call = Mock(side_effect=[{'loaderId': 'new'},
                                        {'result': {'value': [origin + '/source', 'complete']}},
                                        {'result': {'value': [origin + '/project', 'interactive']}},
                                        {'result': {'value': [origin + '/project', 'complete']}},
                                        {'result': {'value': True}}, {'data': 'image'}])
        with patch('site_screenshots.sleep'):
            self.assertEqual(session.photograph(origin + '/project', 390, 844), 'image')
        self.assertEqual([call.args[0] for call in session.call.call_args_list],
                         ['Page.navigate', 'Runtime.evaluate', 'Runtime.evaluate', 'Runtime.evaluate',
                          'Runtime.evaluate', 'Page.captureScreenshot'])

    def test_opencv_counts_pixels_with_any_color_channel_changed(self):
        def png(image):
            output = BytesIO()
            image.save(output, 'PNG')
            return b64encode(output.getvalue()).decode('ascii')

        original = Image.new('RGB', (2, 2))
        modified = original.copy()
        modified.putpixel((0, 0), (0, 0, 1))
        modified.putpixel((1, 1), (1, 2, 3))
        self.assertEqual(pixel_difference(png(original), png(modified), 2, 2), {'different': 2, 'total': 4, 'above16': 0, 'mean': 0.583})
        with self.assertRaisesRegex(ValueError, 'не соответствует'):
            pixel_difference(png(original), png(modified), 2, 3)

    def test_snapshot_origin_serves_only_registered_resources_and_methods(self):
        page = '/scope/source'
        policy = "default-src 'none'"
        with snapshot_origin({page: Resource(b'<h1>Source</h1>', 'text/html', policy)}) as origin:
            parsed = urlsplit(origin)
            connection = HTTPConnection(parsed.hostname, parsed.port, timeout=2)
            self.addCleanup(connection.close)
            for method, path, host, expected in [
                ('GET', page, parsed.netloc, 200), ('POST', page, parsed.netloc, 501),
                ('GET', '/source', parsed.netloc, 404), ('GET', '/scope/../source', parsed.netloc, 404),
                ('GET', page, 'different.test', 404),
            ]:
                with self.subTest(method=method, path=path, host=host):
                    connection.request(method, path, headers={'Host': host})
                    response = connection.getresponse()
                    payload = response.read()
                    self.assertEqual(response.status, expected)
                    if expected == 200:
                        self.assertEqual(payload, b'<h1>Source</h1>')
                        self.assertEqual(response.getheader('Content-Security-Policy'), policy)
