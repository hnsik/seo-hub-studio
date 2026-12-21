from base64 import b64encode
from copy import deepcopy
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ai_content import apply_draft, generate, make_draft
from storage import Conflict, Store

class AiContentTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.project = self.store.get(self.store.list()[0]['id'])
        self.payload = dict(provider='openai', model='example', key='sample-key', field='title',
                            operation='rewrite', max_tokens=200, confirmed=True)

    def test_provider_parsers(self):
        responses = {
            'openai': {'status': 'completed', 'output': [{'type': 'message',
                        'content': [{'type': 'output_text', 'text': 'Hello'}]}]},
            'anthropic': {'content': [{'type': 'text', 'text': 'Hello'}]},
            'gemini': {'candidates': [{'finishReason': 'STOP', 'content': {'parts': [
                {'text': 'hidden', 'thought': True}, {'text': 'Hello'}
            ]}}]},
        }
        for provider, response in responses.items():
            with self.subTest(provider=provider), patch('ai_content.request', return_value=response) as request:
                self.assertEqual(generate(provider, 'test-model', 'sample-key', 200, 'policy', 'prompt'), 'Hello')
                self.assertEqual(generate(provider, 'test-model', 'sample-key', 200, 'policy', 'prompt', image=b'jpeg'), 'Hello')
                body = request.call_args.args[-1]
                encoding = b64encode(b'jpeg').decode()
                if provider == 'openai':
                    self.assertEqual(body['input'][0]['content'][1]['image_url'], 'data:image/jpeg;base64,' + encoding)
                elif provider == 'anthropic':
                    self.assertEqual(body['messages'][0]['content'][0]['source']['data'], encoding)
                else:
                    self.assertEqual(body['contents'][0]['parts'][1]['inlineData']['data'], encoding)

    def test_generation_requires_explicit_confirmation(self):
        with patch('ai_content.generate') as provider:
            with self.assertRaises(ValueError):
                make_draft(self.project, dict(self.payload, confirmed=False))
            provider.assert_not_called()

    def test_draft_leaves_original_intact_until_applied(self):
        with patch('ai_content.generate', return_value='New SEO title'):
            draft = make_draft(self.project, self.payload)
        self.assertEqual(self.store.get(self.project['id'])['title'], draft['original'])
        self.assertNotIn('sample-key', str(draft))
        applied = apply_draft(self.store, self.project, draft, self.project['revision'])
        self.assertEqual(applied['title'], 'New SEO title')
        self.assertEqual(applied['revision'], 2)

    def test_changed_target_rejects_draft(self):
        with patch('ai_content.generate', return_value='New title'):
            draft = make_draft(self.project, self.payload)
        changed = self.store.save(self.project['id'], dict(self.project, title='Manual change'), self.project['revision'])
        with self.assertRaises(Conflict):
            apply_draft(self.store, changed, draft, changed['revision'])

    def test_image_draft_requires_consent_and_cannot_apply_to_replaced_image(self):
        picture = next(block for block in self.project['blocks'] if block['image'])
        payload = dict(self.payload, operation='describe_image', field='alt', block=picture['id'])
        with patch('ai_content.generate', return_value='  Aircraft\n in flight.  ') as provider:
            with self.assertRaises(ValueError):
                make_draft(self.project, dict(payload, confirmed=False), directory=self.store.assets)
            with self.assertRaises(ValueError):
                make_draft(self.project, dict(payload, field='title'), directory=self.store.assets)
            provider.assert_not_called()
            draft = make_draft(self.project, payload, directory=self.store.assets)
            self.assertTrue(provider.call_args.kwargs['image'].startswith(b'\xff\xd8\xff'))
            self.assertNotIn(picture['image'], provider.call_args.args[-1])
            self.assertEqual(draft['candidate'], 'Aircraft in flight.')
            self.assertEqual(draft['image'], picture['image'])
            self.assertEqual(draft['original'], picture['alt'])
        replacement = deepcopy(self.project)
        replacement_block = next(block for block in replacement['blocks'] if block['id'] == picture['id'])
        replacement_block['image'] = 'crash.webp' if picture['image'] != 'crash.webp' else 'avia.webp'
        saved = self.store.save(replacement['id'], replacement, replacement['revision'])
        with self.assertRaisesRegex(Conflict, 'Изображение изменилось'):
            apply_draft(self.store, saved, draft, saved['revision'])
