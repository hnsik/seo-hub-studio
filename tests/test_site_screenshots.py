from base64 import b64decode, b64encode
from io import BytesIO
import json
import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

from site_screenshots import BrowserSession, ORIGIN, Resource, external_environment, pixel_difference


class ScreenshotTests(TestCase):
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
        session = BrowserSession(Mock())
        session.call = Mock(side_effect=[{'loaderId': 'new'},
                                        {'result': {'value': [ORIGIN + '/source', 'complete']}},
                                        {'result': {'value': [ORIGIN + '/project', 'interactive']}},
                                        {'result': {'value': [ORIGIN + '/project', 'complete']}},
                                        {'result': {'value': True}}, {'data': 'image'}])
        with patch('site_screenshots.sleep'):
            self.assertEqual(session.photograph('/project', {}, 390, 844), 'image')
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
        self.assertEqual(pixel_difference(png(original), png(modified), 2, 2), {'different': 2, 'total': 4})
        with self.assertRaisesRegex(ValueError, 'не соответствует'):
            pixel_difference(png(original), png(modified), 2, 3)

    def test_browser_serves_only_registered_resources_and_methods(self):
        socket = Mock()
        session = BrowserSession(socket)
        page = ORIGIN + '/source'
        session.resources = {page: Resource(b'<h1>Source</h1>', 'text/html')}
        for url, method in ((page, 'GET'), (page, 'POST'), (ORIGIN + '/other', 'GET'),
                            ('http://127.0.0.1/unrelated', 'GET'), ('file:///unrelated', 'GET')):
            session.serve({'requestId': 'request', 'request': {'url': url, 'method': method}})
        commands = [json.loads(call.args[0]) for call in socket.send.call_args_list]
        self.assertEqual(commands[0]['method'], 'Fetch.fulfillRequest')
        self.assertEqual(b64decode(commands[0]['params']['body']), b'<h1>Source</h1>')
        self.assertEqual(commands[0]['params']['responseCode'], 200)
        self.assertTrue(all(command['method'] == 'Fetch.failRequest' for command in commands[1:]))
