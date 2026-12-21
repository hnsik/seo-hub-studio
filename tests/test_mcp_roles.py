import asyncio
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app import make_server
from mcp_actions import ROLES
import mcp_proposals as queue
from mcp_screenshots import Screenshots
from mcp_server import make_mcp
from profile_archive import write_archive, restore_archive
import research
from storage import Store, Conflict

ROOT = Path(__file__).resolve().parents[1]


class RoleTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = self.enterContext(make_server(self.root/'profile')).store
        self.ident, self.other = [r['id'] for r in self.store.list()[:2]]
        self.project = self.store.get(self.ident)
        self.hero = self.project['blocks'][1]['id']

    def request(self, operation, **args):
        return queue.request(self.store, self.ident, self.store.get(self.ident)['revision'], operation, **args)

    def apply(self, proposal, **kwargs):
        return queue.review(self.store, self.ident, proposal['id'], 'apply', proposal['revision'], True, **kwargs)

    def test_grants_are_explicit_and_non_transitive(self):
        for mode in ROLES:
            if mode != 'read-only':
                with self.assertRaises(ValueError):
                    make_mcp(self.store, roles=(mode,))
            service = make_mcp(self.store, [self.ident], roles=(mode,), dataset='abc' if mode=='research' else None)
            available = {t.name for t in asyncio.run(service.list_tools())}
            for other, names in ROLES.items():
                self.assertEqual(available.intersection(names), set(names) if mode == other else set())
            self.assertFalse(available.intersection({'get_expenses','get_mobile_screenshot','get_project_screenshot'}))
        for options in [dict(roles=['research']), dict(dataset='d'), dict(roles=['read-only','design-editor']),
                        dict(roles=['admin']), dict(roles=['read-only'],allow_proposals=True)]:
            with self.assertRaises(ValueError):
                make_mcp(self.store,[self.ident],**options)
        for options in [dict(screenshots=True), dict(allow_proposals=True), dict(allow_expenses=True)]:
            with self.assertRaises(ValueError):
                make_mcp(self.store, **options)

    def test_real_stdio_tools_match_spec_and_enforce_scope(self):
        with self.store.connect() as db:
            rows = research.read_csv(b'country,language,engine,query,source,date,volume\nGB,en,google,museum,example,2026-11-30,100')
            dataset = research.save_dataset(db, 'Allowed', rows)
            research.save_dataset(db, 'Hidden', rows)
        args = [str(ROOT/'mcp_server.py'), '--data', str(self.store.root), '--project', self.ident,
                '--dataset', dataset['id'], '--allow-expenses', '--allow-screenshots']
        for role in ROLES:
            if role != 'read-only':
                args.extend(['--role',role])

        async def exercise():
            params = StdioServerParameters(command=sys.executable, args=args, cwd=str(ROOT))
            async with stdio_client(params) as (reader, writer), ClientSession(reader,writer) as session:
                await session.initialize()
                names = {item.name for item in (await session.list_tools()).tools}
                spec = (ROOT/'SPECIFICATION.md').read_text(encoding='utf8').split('## 61.1.')[1].split('## 61.2.')[0]
                required = set(re.findall(r'^- ([a-z_]+)\.',spec,re.M))
                self.assertEqual(len(required),39)
                self.assertFalse(required-names,required-names)

                async def call(op, **kw):
                    result = await session.call_tool(op, dict(project_id=self.ident, **kw))
                    self.assertFalse(result.isError, str(result.content)[:200])
                    return result.structuredContent or json.loads(result.content[0].text)

                blocked = await session.call_tool('request_rollback', dict(project_id=self.other,revision=1,version=1))
                self.assertTrue(blocked.isError)
                for method in ['get_research_results','run_geo_research']:
                    response = await call(method,country='GB')
                    self.assertEqual(response['total'],1)
                    self.assertEqual(response['dataset'],'Allowed')
                    self.assertEqual((await call(method,country='FR'))['total'],0)
                self.assertEqual((await call('get_logs'))['total'],1)
                self.assertIn('Content-Security-Policy',(await call('get_project_preview'))['html'])
                operations = {
                    'create_project':dict(name='New'),
                    'create_from_template':dict(name='New theme',template='Editorial'),
                    'duplicate_project':dict(name='Copy'),
                    'add_block':dict(kind='text',title='New block'),
                    'update_block':dict(block_id=self.hero,profile='mobile',changes={'padding':44}),
                    'move_block':dict(block_id=self.hero,index=3),
                    'remove_block':dict(block_id=self.hero),
                    'update_content':dict(field='title',candidate='Proposed'),
                    'update_theme':dict(accent='#123456'),
                    'generate_content':dict(goal='Write a summary'),
                    'localize_project':dict(language='en',name='English',new_slug='english'),
                    'build_site':{}, 'create_backup':{}, 'request_deployment':dict(provider='sftp'),
                    'import_website':dict(name='Local',html='<h1>Local</h1><p>Museum guide.</p>')}
                for method, kw in operations.items():
                    receipt = await call(method,revision=self.project['revision'],**kw)
                    self.assertEqual(receipt['status'],'pending')
                    status = 'get_import_status' if method == 'import_website' else 'get_task_status'
                    self.assertEqual((await call(status,task_id=receipt['task_id']))['status'],'pending')
                    self.assertEqual((await call('cancel_task',task_id=receipt['task_id']))['status'],'cancelled')
        asyncio.run(exercise())
        self.assertEqual(self.store.get(self.ident),self.project)
        self.assertEqual(len(self.store.list()),3)
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM mcp_snapshots').fetchone()[0],0)

    def test_create_duplicate_template_and_html_leave_anchor_unchanged(self):
        for op, kwargs in [('create_project',dict(language='fr',description='Résumé')),
                           ('duplicate_project',{}),('create_from_template',dict(template='Editorial')),
                           ('import_website',dict(html='<h1>New site</h1><script>bad()</script><p>Read</p>'))]:
            p = self.request(op, name='Site '+op, **kwargs)
            self.assertEqual(self.request(op,name='Site '+op,**kwargs)['id'],p['id'])
            with self.assertRaises(ValueError):
                queue.review(self.store,self.ident,p['id'],'apply',p['revision'])
            saved = self.apply(p)['project']
            self.assertNotEqual(saved['id'],self.ident)
            self.assertEqual(saved['base'],'')
            self.assertNotIn('bad()',json.dumps(saved))
            self.assertEqual(Store(self.store.root).get(saved['id']),saved)
            with self.assertRaises(Conflict):
                self.apply(p)
        self.assertEqual(self.store.get(self.ident),self.project)
        self.assertEqual(len(self.store.list()),7)

    def test_add_move_style_and_remove_retains_history(self):
        p = self.request('add_block',kind='text',title='Test',body='Body',index=2)
        self.assertIn('Body',queue.preview(self.store,self.ident,p['id']))
        added = self.apply(p)['project']['blocks'][2]
        self.assertEqual(added['title'],'Test')
        moved = self.apply(self.request('move_block',block_id=added['id'],index=3))['project']
        self.assertEqual(moved['blocks'][3],added)
        updated = self.apply(self.request('update_block',block_id=added['id'],profile='mobile',
                                          changes={'text_size':18,'padding':16}))['project']
        self.assertEqual(updated['blocks'][3]['layout']['mobile']['padding'],16)
        p = self.request('remove_block',block_id=added['id'])
        with self.assertRaises(ValueError):
            self.apply(p)
        saved = self.apply(p,destructive=True)['project']
        self.assertEqual(saved['blocks'],self.project['blocks'])
        self.assertEqual(len(self.store.history(self.ident)),4)

    def test_linked_page_content_and_rollback_are_versioned(self):
        localized = self.apply(self.request('localize_project',slug='',language='en',new_slug='english',name='English'))['project']
        page = localized['pages'][0]
        self.assertEqual(page['translation_of'],'index')
        self.assertNotEqual(page['blocks'][1]['id'],self.hero)
        p = self.request('update_content',slug='english',field='block_title',
                         block_id=page['blocks'][1]['id'],candidate='Museum')
        self.assertIn('Museum',queue.preview(self.store,self.ident,p['id']))
        saved = self.apply(p)['project']
        self.assertEqual(saved['pages'][0]['blocks'][1]['title'],'Museum')
        self.assertEqual(saved['blocks'],self.project['blocks'])
        rollback = self.request('request_rollback',version=1)
        with self.assertRaises(ValueError):
            self.apply(rollback)
        restored = self.apply(rollback,destructive=True)['project']
        self.assertEqual(restored,dict(self.project,revision=4))
        self.assertEqual(self.store.snapshot(self.ident,3),saved)

    def test_stale_requests_cannot_apply_even_if_field_is_unchanged(self):
        legacy = queue.propose(self.store,self.ident,1,'title','Pending title')
        p = self.request('update_theme',background='#112233')
        self.store.save(self.ident,dict(self.project, name='Manual'),1)
        for item in [legacy,p]:
            with self.assertRaises(Conflict):
                queue.review(self.store,self.ident,item['id'],'apply',2,True)
            with self.assertRaises(Conflict):
                queue.preview(self.store,self.ident,item['id'])
            with self.assertRaises(KeyError):
                queue.review(self.store,self.other,item['id'],'reject',1)
            self.assertEqual(queue.review(self.store,self.ident,item['id'],'reject',2)['proposal']['status'],'rejected')

    def test_invalid_operations_never_reach_review(self):
        for op,args in [('update_theme',dict(accent='123')),
                        ('add_block',dict(kind='custom_html',body='Fail',title='Fail')),
                        ('add_block',dict(kind='text',index=-1,body='Fail',title='Fail')),
                        ('update_block',dict(block_id=self.hero,profile='mobile',changes={'image':'file.jpg'})),
                        ('update_block',dict(block_id=self.hero,profile='mobile',changes={'text_size':500})),
                        ('move_block',dict(block_id=self.hero,index=101)),
                        ('request_deployment',dict(provider='unknown')),
                        ('create_from_template',dict(template='unknown',name='X'))]:
            with self.subTest(op=op), self.assertRaises(ValueError):
                self.request(op,**args)
        with self.store.connect() as db:
            self.assertFalse(queue.list_proposals(db,self.ident))

    def test_reviewed_archives_cannot_be_downloaded_by_mcp(self):
        for op, filename in [('build_site','index.html'),('create_backup','project.json')]:
            entry = self.request(op)
            data = dict(id=self.ident,revision=1,proposal=entry['id'])
            with self.assertRaises(ValueError):
                queue.archive(self.store,data)
            with self.assertRaises(ValueError):
                self.apply(entry)
            with ZipFile(BytesIO(queue.archive(self.store,dict(data,confirmed=True)))) as z:
                self.assertIsNone(z.testzip())
                self.assertTrue(z.read(filename))
            with self.assertRaises(Conflict):
                queue.archive(self.store,dict(data,confirmed=True))
            self.assertEqual(queue.task(self.store,self.ident,entry['id'],[])['status'],'prepared')

    def test_review_does_not_publish_or_pay(self):
        with patch('ai_content.request',side_effect=AssertionError), patch('publishing.list_deployments',side_effect=AssertionError):
            for op,args in [('request_deployment',dict(provider='vercel')),
                            ('generate_content',dict(goal='Brief',field='title'))]:
                entry = self.request(op,**args)
                result = self.apply(entry)
                self.assertEqual(result['proposal']['status'],'forwarded')
                self.assertIsNone(result['project'])
        self.assertEqual(self.store.get(self.ident),self.project)

    def test_concurrent_decision_creates_only_one_copy(self):
        p = self.request('duplicate_project', name='Duplicate')
        def approve(_):
            try:
                return self.apply(p)['proposal']['status']
            except Conflict:
                return 'stale'
        with ThreadPoolExecutor(4) as pool:
            statuses = list(pool.map(approve,range(4)))
        self.assertEqual(statuses.count('applied'),1)
        self.assertEqual(len(self.store.list()),4)

    def test_queue_and_cancellation_survive_profile_transfer(self):
        job = self.request('update_theme',accent='#214f8c')
        with self.assertRaises(ValueError):
            queue.task(self.store,self.ident,job['id'],{'remove_block'},True)
        archive = self.root/'profile.zip'
        write_archive(self.store.root,archive)
        restored = self.enterContext(make_server(restore_archive(self.store.root,archive))).store
        self.assertEqual(queue.task(self.store,self.ident,job['id'],{'update_theme'},True)['status'],'cancelled')
        with self.assertRaises(Conflict):
            self.apply(job)
        saved = queue.review(restored,self.ident,job['id'],'apply',1,True)['project']
        self.assertEqual(saved['accent'],'#214f8c')
        self.assertEqual(self.store.get(self.ident), self.project)

    def test_captures_are_bounded_scoped_and_cancellable(self):
        released = Event()
        worker = Screenshots(self.store.assets)
        try:
            with patch('mcp_screenshots.take_project',side_effect=lambda *a: released.wait(5) and 'cG5n'):
                tasks = [worker.start(self.project,'',390)['task_id'] for _ in range(3)]
                with self.assertRaises(ValueError):
                    worker.start(self.project,'',390)
                with self.assertRaises(KeyError):
                    worker.status(self.other,tasks[0])
                for task in tasks:
                    self.assertEqual(worker.status(self.ident,task,True)['status'],'cancelled')
                released.set()
                worker.worker.shutdown()
                for task in tasks:
                    self.assertNotIn('data',worker.status(self.ident,task))
                with patch('mcp_screenshots.monotonic',return_value=monotonic()+610):
                    with self.assertRaises(KeyError):
                        worker.status(self.ident,tasks[0])
        finally:
            released.set()
            worker.worker.shutdown()
