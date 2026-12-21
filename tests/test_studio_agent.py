from io import BytesIO
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import analytics
from app import make_server
import research
from storage import Conflict
import studio_agent as agent
import user_templates


class AgentTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.store = self.enterContext(make_server(self.root)).store
        self.first = next(item for item in self.store.list() if item['name'] == 'Falling Pickaxe')
        self.ident = self.first['id']
        self.original = self.store.get(self.ident)

    def start(self, *allowed, **options):
        data = dict(allowed=list(allowed), projects=[self.first])
        data.update(options)
        return agent.plan(self.store, data)['id']

    def test_read_only_report_uses_selected_data_and_revision_bound_export(self):
        with self.store.connect() as db:
            dataset = research.save_dataset(db, 'Частоты', [
                dict(country='RU', query='карты', volume=30, engine='Google', source='test', date='2026-01-01'),
                dict(country='KZ', query='музей', volume=None)])
        token = self.start(*agent.READ, dataset=dataset['id'])
        with self.assertRaises(ValueError):
            agent.build(self.store, token)
        entry = agent.step(self.store, 'run', dict(id=token))
        self.assertEqual(entry['state'], 'complete', entry['report'].get('error'))
        report = entry['report']
        self.assertEqual(report['research']['measured'], 1)
        self.assertEqual(report['research']['top'][0]['query'], 'карты')
        results = report['projects'][0]['results']
        self.assertEqual(set(results), set(agent.READ) - {'build', 'research'})
        self.assertEqual(results['traffic'], [])
        self.assertTrue(all(item['advice'] for item in results['seo']['findings']))
        with ZipFile(BytesIO(agent.build(self.store, token))) as archive:
            self.assertEqual(len([n for n in archive.namelist() if n.endswith('/index.html')]), 1)
        self.assertEqual(self.store.get(self.ident), self.original)
        self.store.save(self.ident, dict(self.original, title='Новая версия'), self.first['revision'])
        with self.assertRaises(Conflict):
            agent.build(self.store, token)

    def test_traffic_comparison_requires_two_full_weeks_per_source(self):
        rows = [dict(key=f'2026-06-{i:02d}', clicks=10 if i <= 7 else 5, impressions=100, position=2)
                for i in range(1, 15)]
        with self.store.connect() as db:
            for domain, days in [('example.org', rows), ('other.example', rows[1:])]:
                analytics.save_daily(db, self.ident, dict(provider='google', dimension='date',
                                     target='sc-domain:'+domain, rows=days))
            full, partial = sorted(agent.comparison(db, self.ident), key=lambda row: row['target'])
            self.assertEqual(full['delta'], -35)
            self.assertIn('CTR', full['advice'])
            self.assertNotIn('delta', partial)
            self.assertEqual(partial['days'], [6,7])
            self.assertIn('пропущенные', partial['advice'])

    def test_all_edit_tools_review_reopen_and_atomic_copy(self):
        with self.store.connect() as db:
            preset = user_templates.save(db, self.original, 'Образец')
        token = self.start(*agent.WRITE, design='Акцент #089967', template=preset['id'],
                           content=dict(title='Заголовок копии', body='Проверка <script>alert(1)</script>'))
        entry = agent.step(self.store, 'run', dict(id=token))
        self.assertEqual(entry['state'], 'review', entry['report'].get('error'))
        self.assertNotIn('candidates', entry)
        self.assertNotIn('<script>alert(1)</script>', agent.preview(self.store, token, self.ident))
        with self.assertRaises(Conflict):
            agent.step(self.store, 'apply', dict(id=token))
        with make_server(self.root) as reopened:
            with reopened.store.connect() as db:
                self.assertEqual(agent.info(db, token), entry)
                self.assertEqual(len(user_templates.listing(db)), 1)
            result = agent.step(reopened.store, 'apply', dict(id=token, confirmed=True))
        self.assertEqual(result['state'], 'applied')
        copy = self.store.get(result['report']['saved'][0]['id'])
        self.assertEqual(copy['accent'], '#089967')
        self.assertEqual(copy['base'], '')
        self.assertEqual(copy['title'], 'Заголовок копии')
        self.assertEqual(self.store.get(self.ident), self.original)
        with self.store.connect() as db:
            self.assertEqual(len(user_templates.listing(db)), 2)
            self.assertEqual(agent.history(db)[0]['state'], 'applied')
        with self.assertRaises(Conflict):
            agent.step(self.store, 'apply', dict(id=token, confirmed=True))
        with self.assertRaises(KeyError):
            agent.preview(self.store, token, self.ident)

    def test_reject_and_apply_to_original_with_history(self):
        for decision in ('reject', 'apply'):
            token = self.start('content', content=dict(title='Правка заголовка'))
            agent.step(self.store, 'run', dict(id=token))
            agent.step(self.store, decision, dict(id=token, confirmed=True))
            with self.store.connect() as db:
                self.assertEqual(agent.load(db, token)['candidates'], {})
            if decision == 'reject':
                self.assertEqual(self.store.get(self.ident), self.original)
        self.assertEqual(self.store.get(self.ident)['revision'], self.first['revision'] + 1)
        self.assertTrue(self.store.history(self.ident))

    def test_stale_batch_rolls_back_and_stale_plan_records_failure(self):
        projects = self.store.list()[:2]
        request = dict(projects=projects, design='Акцент #123462')
        a, b = [self.start('design', **request) for _ in range(2)]
        agent.step(self.store, 'run', dict(id=a))
        last = projects[1]
        self.store.save(last['id'], dict(self.store.get(last['id']), title='Другая версия'), last['revision'])
        with self.assertRaises(Conflict):
            agent.step(self.store, 'apply', dict(id=a, confirmed=True))
        self.assertEqual(self.store.get(projects[0]['id'])['revision'], projects[0]['revision'])
        self.assertEqual(agent.step(self.store, 'run', dict(id=b))['state'], 'failed')

    def test_local_commands_cannot_grant_access(self):
        token = self.start('seo', 'mobile', 'links', command='Проверь все битые ссылки')
        with self.store.connect() as db:
            self.assertEqual(agent.info(db, token)['plan']['tools'], ['links'])
        for allowed in (['publish'], ['design', 'design'], ['seo'], [{}]):
            with self.assertRaises(ValueError):
                self.start(*allowed, command='Создай копию')
        token = self.start('duplicate', 'design', command='Создай копию Falling Pickaxe и измени цветовую схему')
        entry = agent.step(self.store, 'run', dict(id=token))
        self.assertEqual(entry['plan']['tools'], ['duplicate', 'design'])
        self.assertEqual(entry['state'], 'review')

    def test_model_reply_never_expands_permissions_or_stores_keys(self):
        data = dict(billing=self.ident, key='test-only-private', provider='gemini', model='fixture', command='SEO')
        with patch('ai_content.generate') as generate:
            with self.assertRaises(ValueError):
                self.start('seo', **data)
            generate.assert_not_called()
            data['confirmed'] = True
            for proposal in [dict(tools=['seo', 'duplicate']), dict(tools=['seo'], content={'title':'X'}),
                             dict(tools=['seo'], url='bad'), dict(tools=['design'], design=[dict(op='page', value='X')])]:
                generate.return_value = json.dumps(proposal)
                with self.assertRaises(ValueError):
                    self.start('seo', 'design', **data)
            generate.return_value = json.dumps(dict(tools=['seo']))
            token = self.start('seo', **data)
            self.assertNotIn('original', json.loads(generate.call_args.args[-1]))
            with self.store.connect() as db:
                self.assertNotIn(data['key'], str(agent.load(db, token)))
                self.assertEqual(len(agent.history(db)), 1)
