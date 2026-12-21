from tempfile import TemporaryDirectory
import unittest

from editorial import edit, review
from pages import change_page
from presets import block
from storage import Conflict, Store

class EditorialTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.store = Store(temp)
        self.project = next(self.store.get(row['id']) for row in self.store.list() if row['name'] == 'Crash Miner')

    def test_preview_is_read_only_and_apply_preserves_url(self):
        project = self.project
        project['blocks'].append(block('links', 'Sources', 'Miner manual|https://example.org/miner'))
        saved = self.store.save(project['id'], project, project['revision'])
        options = dict(id=saved['id'], revision=saved['revision'], find='miner', replacement='Guide')
        report = edit(self.store, options)
        self.assertGreater(report['total'], 0)
        self.assertEqual(self.store.get(saved['id']), saved)
        result = edit(self.store, dict(options, apply=True))['project']
        self.assertEqual(result['blocks'][-1]['body'], 'Guide manual|https://example.org/miner')
        self.assertEqual(self.store.history(saved['id'])[0]['revision'], saved['revision'])
        with self.assertRaises(Conflict):
            edit(self.store, dict(options, apply=True))

    def test_detects_shared_body_and_malformed_rows(self):
        text = 'A complete and sufficiently long paragraph appears on another page without any changes.'
        project = self.project
        project['blocks'].append(block('text', 'Overview', text))
        project['blocks'].append(block('faq', 'Broken FAQ', 'Question only'))
        saved = self.store.save(project['id'], project, project['revision'])
        copy = change_page(self.store, dict(id=saved['id'], revision=saved['revision'], action='duplicate',
                                            slug='copy', name='Copy'))
        report = review(copy)
        self.assertTrue(any('Broken FAQ' in item['message'] for item in report['warnings']))
        self.assertTrue(any({row['page'] for row in group} == {'Crash Miner', 'Copy'}
                            for group in report['duplicates']))

    def test_quality_separates_editorial_signals_and_never_changes_text(self):
        from presets import project
        from copy import deepcopy
        line = 'Этот абзац повторяется без изменения текста на одной странице дважды.'
        draft = project('Тест', '', '#112233', '#112255', [
            block('hero', 'Описание'), block('text', 'Отзывы', line + '\n' + line),
            block('text', 'Proof', 'Today in 2021 we guaranteed that the the program always works on every platform.'),
            block('text', 'Пример', ' '.join(['пример'] * 37)),
            block('facts', 'Параметры', 'Вес|10 кг\nВес|12 кг')])
        draft['lang'] = 'ru'
        saved = self.store.create(draft)
        baseline = deepcopy(saved)
        issues = review(saved, 'выбор маршрута')['quality']
        self.assertTrue({'intent','density','translation','readability','claim','review','conflict',
                         'language','age','sources','repetition'} <= {row['code'] for row in issues['items']})
        self.assertEqual(saved, baseline)
        self.assertEqual(self.store.get(saved['id']), saved)
        self.assertNotIn('выбор маршрута', str(issues))
        saved['blocks'].append(block('sources', 'Источник', 'Описание|https://lake.example/guide'))
        self.assertNotIn('sources', {r['code'] for r in review(saved)['quality']['items']})
        for invalid in (None, [], 'x' * 301):
            with self.assertRaises(ValueError):
                review(saved, invalid)

    def test_quality_caps_large_reports_and_compares_paragraphs_only_within_one_page(self):
        from copy import deepcopy
        line = 'Six birds rest beside the tall tree at sunset.'
        draft = deepcopy(self.project)
        sample = dict(block('text', 'Review', line), id='note')
        draft['blocks'] = [sample]
        draft['pages'] = [dict(name='Another', lang='en', slug='another', blocks=[sample])]
        self.assertNotIn('repetition', {r['code'] for r in review(draft)['quality']['items']})
        draft['blocks'] = [sample] * 202
        result = review(draft)['quality']
        self.assertGreater(result['total'], 200)
        self.assertEqual(len(result['items']), 200)
