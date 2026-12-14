from io import BytesIO
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from app import make_server
import games
import render
import site_wizard as wizard
from storage import Conflict


class WizardTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.store = self.enterContext(make_server(self.root)).store
        self.brief = dict(topic='Музеи', name='Гид', geo='ru', lang='ru', engine='google',
                          kind='one', template=0, blocks=list(wizard.BLOCKS), body='Старинные карты',
                          summary='Путеводитель', keywords='карты\nмаршруты', base='https://example.org/',
                          references='https://ref.example/', sources='https://source.example/',
                          faq='Открыто?|Да', facts='Залы|Семь', steps='Вход\nВыход',
                          image='avia.webp', alt='Карта')

    def test_six_kinds_make_complete_exports(self):
        for kind, sections in [('one', ''), ('micro', 'Галерея|Фотографии'), ('review', ''),
                               ('info', ''), ('multi', 'en|Guide|Maps\nfr|Guide FR|Cartes'),
                               ('portal', 'Архив|Документы\nПоездки|Автобусы')]:
            with self.subTest(kind=kind):
                data = wizard.prepare(self.store, dict(brief=dict(self.brief, kind=kind, sections=sections)))
                self.assertEqual(data['absent'], ['маршруты'])
                self.assertTrue(data['content']['warnings'])
                self.assertIn('findings', data['seo'])
                self.assertIn('mobile', data)
                self.assertEqual(len(data['pages']), 1 + len(sections.splitlines()))
                project = wizard.create(self.store, dict(draft=data['id'], confirmed=True))
                self.assertEqual(project['organization']['geo'], 'RU')
                with ZipFile(BytesIO(render.export(project, self.store.assets))) as archive:
                    html = archive.read('index.html').decode()
                    self.assertNotIn('ref.example', html)
                    self.assertIn('source.example', html)
                    self.assertIn('Карта', html)
                    for page in project.get('pages', []):
                        self.assertIn(page['slug']+'.html', html)
                        self.assertIn('index.html', archive.read(page['slug']+'.html').decode())
                    if kind == 'multi':
                        self.assertIn('hreflang="fr"', html)
                        self.assertIn('Cartes', wizard.preview(self.store, data['id'], 'page-2'))
                    if kind == 'portal':
                        self.assertIn('article_grid', [b['kind'] for b in project['blocks']])

    def test_draft_survives_reopening_and_requires_single_confirmation(self):
        count = len(self.store.list())
        data = wizard.prepare(self.store, dict(brief=dict(self.brief, body='<script>oops()</script>')))
        self.assertEqual(len(self.store.list()), count)
        self.assertNotIn('<script>oops()', wizard.preview(self.store, data['id'], ''))
        with make_server(self.root) as reopened:
            store = reopened.store
            self.assertEqual(wizard.review(store, data['id']), data)
            request = dict(draft=data['id'])
            with self.assertRaises(ValueError):
                wizard.create(store, request)
            request['confirmed'] = True
            item = wizard.create(store, request)
            self.assertEqual(wizard.review(store, data['id'])['project'], item['id'])
            with self.assertRaises(Conflict):
                wizard.create(store, request)
        self.assertEqual(len(self.store.list()), count+1)

    def test_card_snapshot_and_optional_adaptation(self):
        with self.store.connect() as db:
            card = games.save(db, dict(name='Исследование', description='Правила игры', mechanics='Описание хода',
                                       source='https://games.example/', verified_on='2025-01-01', rtp='94.5'))
        brief = dict(self.brief, game=card['id'], body='', summary='', facts='', adapt=False)
        result = wizard.prepare(self.store, dict(brief=brief))
        self.assertEqual(result['adjustments'], 0)
        html = wizard.preview(self.store, result['id'], '')
        for part in ['Правила игры', 'Описание хода', 'games.example', '94.5%']:
            self.assertIn(part, html)

    def test_bad_briefs_do_not_reach_model(self):
        with patch('ai_content.generate') as generate:
            for change in [dict(geo='ZZ'), dict(lang='ru/'), dict(template=True), dict(image='../avia.webp'),
                           dict(kind='multi', sections='RU|Зал|Текст'), dict(kind='portal', sections='Тема|Текст'),
                           dict(sources='javascript:alert(1)'), dict(base='https://a.example:bad/'),
                           dict(references='https://user:pass@example.org'), dict(faq='Нет ответа'),
                           dict(blocks=['text','text']), dict(blocks=['code']), dict(adapt=1)]:
                with self.subTest(change=change), self.assertRaises(ValueError):
                    wizard.prepare(self.store, dict(brief=dict(self.brief, **change), provider='openai',
                                   key='test-only', billing=self.store.list()[0]['id'], model='mock', confirmed=True))
            generate.assert_not_called()

    def test_generation_consent_strict_answer_and_key_privacy(self):
        data = dict(brief=self.brief, billing=self.store.list()[0]['id'], provider='openai',
                    model='fixture', key='test-only-secret')
        with patch('ai_content.generate', return_value='{"summary":"Тема","body":"Текст","script":"x"}') as generate:
            with self.assertRaises(ValueError):
                wizard.prepare(self.store, data)
            generate.assert_not_called()
            data['confirmed'] = True
            with self.assertRaises(ValueError):
                wizard.prepare(self.store, data)
            generate.return_value = json.dumps(dict(summary='Тема', body='Новый материал'))
            draft = wizard.prepare(self.store, data)
            self.assertNotIn('ref.example', generate.call_args.args[-1])
        self.assertIn('Новый материал', wizard.preview(self.store, draft['id'], ''))
        with self.store.connect() as db:
            self.assertEqual(len(wizard.drafts(db)), 1)
            self.assertNotIn(data['key'], str(dict(wizard.read(db, draft['id']))))
