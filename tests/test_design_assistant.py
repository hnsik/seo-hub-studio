import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from design_assistant import Drafts, EXAMPLES, offline, transform
from render import site_files
from storage import Conflict, Store


class DesignAssistantTests(TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(TemporaryDirectory()))
        self.project = self.store.get(self.store.list()[0]['id'])
        self.drafts = Drafts()
        self.data = dict(id=self.project['id'], page='', revision=self.project['revision'],
                         provider='local', goal='Увеличь главный баннер\nДобавь таблицу характеристик')

    def test_local_examples_render_discard_and_expire_without_saving(self):
        with patch('ai_content.generate') as generate:
            for example in EXAMPLES:
                with self.subTest(example=example):
                    plan = self.drafts.prepare(self.store, dict(self.data, goal=example))
                    proposal = self.drafts.get(plan['draft'])
                    self.assertTrue(plan['changes'])
                    files = site_files(proposal['candidate'], self.store.assets)
                    self.assertNotEqual(files['index.html'] if len(plan['pages']) == 1 else files['page-1.html'],
                                        site_files(self.project, self.store.assets)['index.html'])
                    self.drafts.discard(plan['draft'])
                    with self.assertRaises(KeyError):
                        self.drafts.get(plan['draft'])
            generate.assert_not_called()
        plan = self.drafts.prepare(self.store, self.data)
        with patch('design_assistant.monotonic', return_value=float('inf')), self.assertRaises(KeyError):
            self.drafts.get(plan['draft'])
        self.assertEqual(self.store.get(self.project['id']), self.project)
        self.assertFalse(self.store.history(self.project['id']))

    def test_apply_restores_original_exactly_and_rejects_reuse(self):
        plan = self.drafts.prepare(self.store, self.data)
        request = dict(self.data, draft=plan['draft'])
        for bad in [request, dict(request, id='wrong', confirmed=True), dict(request, revision=True, confirmed=True)]:
            with self.assertRaises(ValueError):
                self.drafts.apply(self.store, bad)
        saved = self.drafts.apply(self.store, dict(request, confirmed=True))
        self.assertEqual(saved['revision'], self.project['revision']+1)
        self.assertIn('data_table', [row['kind'] for row in saved['blocks']])
        self.assertEqual(self.store.get(saved['id']), saved)
        self.assertEqual(self.store.snapshot(saved['id'], self.project['revision']), self.project)
        with self.assertRaises(KeyError):
            self.drafts.apply(self.store, dict(request, confirmed=True))
        restored = self.store.restore(saved['id'], self.project['revision'], saved['revision'])
        self.assertEqual(restored, dict(self.project, revision=restored['revision']))

    def test_edit_other_page_and_detect_stale_version(self):
        plan = self.drafts.prepare(self.store, dict(self.data, goal='Добавь страницу Расписание'))
        saved = self.drafts.apply(self.store, dict(self.data, draft=plan['draft'], confirmed=True))
        self.assertTrue(saved['pages'][0]['noindex'])
        request = dict(self.data, revision=saved['revision'], page=plan['pages'][1])
        edit = self.drafts.prepare(self.store, request)
        candidate = self.drafts.get(edit['draft'])['candidate']
        self.assertEqual(candidate['blocks'], self.project['blocks'])
        self.assertEqual(candidate['pages'][0]['blocks'][-1]['kind'], 'data_table')
        self.store.save(saved['id'], dict(saved, title='Concurrent'), saved['revision'])
        with self.assertRaises(Conflict):
            self.drafts.apply(self.store, dict(request, draft=edit['draft'], confirmed=True))
        self.assertEqual(self.store.get(saved['id'])['title'], 'Concurrent')

    def test_cloud_input_is_minimal_and_response_is_never_arbitrary_project_data(self):
        data = dict(self.data, provider='openai', model='example', key='test-key', goal='Синий акцент')
        with patch('ai_content.generate', return_value='[{"op":"accent","value":"#155393"}]') as generate:
            with self.assertRaises(ValueError):
                self.drafts.prepare(self.store, data)
            generate.assert_not_called()
            plan = self.drafts.prepare(self.store, dict(data, confirmed=True))
            prompt = json.loads(generate.call_args.args[-1])
            self.assertEqual(set(prompt['context']), {'background', 'accent', 'font', 'blocks'})
            self.assertNotIn(self.project['name'], json.dumps(prompt))
            entry = self.drafts.get(plan['draft'])
            self.assertEqual(entry['candidate']['accent'], '#155393')
            self.assertNotIn('test-key', str(entry))
            for response in ['garbage', '[]', '[{"op":"page","value":"<script>"}]',
                             '[{"op":"darken"},{"op":"code"}]', '[{"op":"accent","value":"red"}]',
                             '[{"op":"table","url":"https://example.org"}]']:
                generate.return_value = response
                with self.assertRaises(ValueError):
                    self.drafts.prepare(self.store, dict(data, confirmed=True))
        self.assertEqual(self.store.get(self.project['id']), self.project)

    def test_unknown_local_instructions_and_oversized_plans_are_rejected(self):
        with self.assertRaises(ValueError):
            offline('Измени шрифт\nНеподдерживаемая операция')
        with self.assertRaises(ValueError):
            transform(self.project, '', [{'op': 'table'}]*13)
        palette, _, _ = transform(self.project, '', offline('Шрифт mono\nФон #345678\nТекст #ffffff'))
        self.assertEqual(palette['background'], '#345678')
        self.assertEqual(palette['theme_style']['font'], 'mono')
        self.assertEqual(palette['theme_style']['paragraph_color'], '#ffffff')
