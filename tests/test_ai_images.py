from base64 import b64encode
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

import ai_images
from test_image_processing import raster_fixture


def provider_response(provider, image):
    encoded = b64encode(image).decode()
    if provider == 'openai':
        return {'data': [{'b64_json': encoded}]}
    return {'candidates': [{'finishReason': 'STOP', 'content': {'parts': [
        {'inlineData': {'mimeType': 'image/png', 'data': encoded}},
    ]}}]}


class AiImageTests(TestCase):
    def setUp(self):
        self.options = dict(provider='openai', model='test-image', key='sample-test-key', confirmed=True,
                            prompt='A simple blue mark', purpose='logo', ratio='1:1')

    def test_provider_requests_and_generated_raster_validation(self):
        image = raster_fixture()
        for provider in ('openai', 'gemini'):
            with (self.subTest(provider=provider),
                  patch('ai_content.request', return_value=provider_response(provider, image)) as request):
                result, payload, content_type = ai_images.generate(dict(self.options, provider=provider))
                self.assertEqual((payload, content_type), (image, 'image/png'))
                self.assertEqual((result['width'], result['height']), (96, 64))
                self.assertEqual(result['filename'], sha256(image).hexdigest() + '.png')
                self.assertNotIn('sample-test-key', str(result))
                _, path, headers, body = request.call_args.args
                if provider == 'openai':
                    self.assertEqual(path, '/v1/images/generations')
                    self.assertEqual((body['n'], body['size'], body['background']), (1, '1024x1024', 'transparent'))
                else:
                    self.assertEqual(path, '/v1beta/models/test-image:generateContent')
                    config = body['generationConfig']
                    self.assertEqual(config['responseModalities'], ['IMAGE'])
                    self.assertEqual(config['imageConfig'], {'aspectRatio': '1:1'})
                self.assertIn('sample-test-key', ' '.join(headers.values()))

    def test_consent_and_provider_errors_leave_no_preview(self):
        with patch('ai_content.request') as request:
            for options in (dict(confirmed=False), dict(provider='anthropic'), dict(prompt=''), dict(ratio='4:4')):
                with self.subTest(options=options), self.assertRaises(ValueError):
                    ai_images.generate(dict(self.options, **options))
            request.assert_not_called()
        for payload in ({'data': [{'url': 'https://invalid.example/image.png'}]},
                        {'data': [{'b64_json': '***'}]}, provider_response('openai', b'\x89PNG\r\n\x1a\ntruncated')):
            with (self.subTest(payload=payload), patch('ai_content.request', return_value=payload),
                  self.assertRaises(ValueError)):
                ai_images.generate(self.options)

    def test_previews_are_project_scoped_and_expire(self):
        records = ai_images.Drafts()
        with (patch('ai_content.request', return_value=provider_response('openai', raster_fixture())),
              patch('ai_images.monotonic', return_value=30)):
            draft = records.create('first', self.options)
            self.assertEqual(records.get('first', draft['draft'])[0]['filename'], draft['filename'])
            with self.assertRaises(KeyError):
                records.get('second', draft['draft'])
        with patch('ai_images.monotonic', return_value=30 + ai_images.DRAFT_TTL), self.assertRaises(KeyError):
            records.get('first', draft['draft'])
