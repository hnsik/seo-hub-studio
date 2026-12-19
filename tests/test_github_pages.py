from base64 import b64decode, b64encode
from hashlib import sha1
from io import BytesIO
import json
import asyncio
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit
from zipfile import ZipFile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app import make_server
import github_pages
from presets import block, project
import site_center
import site_migration
from storage import Conflict

REPOSITORY = 'studio-owner/example-web'
BRANCH = 'publish/site'
TARGET = 'https://studio-owner.github.io/example-web/'
TOKEN = 'github_pat_demo_token'
API_ROOT = '/repos/' + REPOSITORY
OTHER = 'docs/unmanaged.txt'


def demo_project():
    site = project('Example exported web', 'Demo copy', '#123456', '#112244', [block('hero', 'Example exported web')])
    site['pages'] = [dict(slug='guide', name='Guide', lang='en', title='Guide', description='Guide description',
                          blocks=[block('hero', 'Guide')])]
    return site


def fake_oid(text):
    return sha1(text.encode(), usedforsecurity=False).hexdigest()


class GithubPagesService:
    def __init__(self, folder='/docs'):
        self.files = {OTHER: b'Existing user data', 'README.md': b'Existing readme'}
        self.folder = folder
        self.head = fake_oid('initial')
        self.requests = []
        self.updates = []
        self.builds = []
        self.blobs = {github_pages.blob_id(value): value for value in self.files.values()}
        self.parent = None
        self.message = 'Initial branch commit'
        self.disconnect = False
        self.build_type = 'legacy'

    def mapped_tree(self):
        tree = {}
        for path, payload in self.files.items():
            parts = path.split('/')
            for index in range(1, len(parts)):
                parent = '/'.join(parts[:index])
                tree[parent] = dict(path=parent, type='tree', mode='040000', sha=fake_oid(parent))
            tree[path] = dict(path=path, type='blob', mode='100644', sha=github_pages.blob_id(payload))
        return list(tree.values())

    def __call__(self, path, token, data=None, **options):
        if token != TOKEN:
            raise AssertionError('Unexpected test token')
        self.requests.append(path)
        if path == API_ROOT:
            return dict(id=42, full_name=REPOSITORY)
        if path == API_ROOT + '/pages':
            return dict(build_type=self.build_type, source=dict(branch=BRANCH, path=self.folder), html_url=TARGET)
        if path == API_ROOT + '/git/ref/heads/' + BRANCH:
            return dict(ref='refs/heads/' + BRANCH, object=dict(type='commit', sha=self.head))
        if path == API_ROOT + '/git/commits/' + self.head:
            return dict(sha=self.head, tree=dict(sha=fake_oid('tree')), message=self.message,
                        parents=[dict(sha=self.parent)] if self.parent else [])
        if path == API_ROOT + '/git/trees/' + fake_oid('tree') + '?recursive=1':
            return dict(sha=fake_oid('tree'), truncated=False, tree=self.mapped_tree())
        if path == API_ROOT + '/pages/builds?per_page=30':
            return self.builds
        if path.startswith(API_ROOT + '/git/blobs/'):
            oid = path.rsplit('/', 1)[1]
            payload = self.blobs[oid]
            return dict(sha=oid, size=len(payload), encoding='base64', content=b64encode(payload).decode())
        if path != '/graphql':
            raise AssertionError(path)
        args = data['variables']['input']
        self.updates.append(args)
        if args['branch'] != dict(repositoryNameWithOwner=REPOSITORY, branchName=BRANCH):
            raise AssertionError(args['branch'])
        if args['expectedHeadOid'] != self.head:
            return dict(errors=[dict(type='STALE_DATA')])
        for row in args['fileChanges']['additions']:
            payload = b64decode(row['contents'], validate=True)
            self.files[row['path']] = payload
            self.blobs[github_pages.blob_id(payload)] = payload
        for row in args['fileChanges']['deletions']:
            del self.files[row['path']]
        self.parent = self.head
        self.head = fake_oid('commit ' + str(len(self.updates)))
        self.message = args['message']['headline'] + '\n\n' + args['message']['body']
        if self.disconnect:
            raise ValueError('Socket closed after commit')
        return dict(data=dict(createCommitOnBranch=dict(commit=dict(oid=self.head))))


class GithubPagesTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.server = self.enterContext(make_server(self.root))
        self.store = self.server.store
        self.project = self.store.create(demo_project())
        self.remote = GithubPagesService()
        self.enterContext(patch('github_api.request', side_effect=self.remote))

    def plan(self):
        return github_pages.prepare(self.store, self.project, dict(
            repository=REPOSITORY, token=TOKEN, revision=self.project['revision']))

    def apply(self, plan, **overrides):
        raw = dict(plan=plan['id'], repository=REPOSITORY, token=TOKEN, confirmed=True)
        return github_pages.publish(self.store, self.project, dict(raw, **overrides))

    def test_site_files_confirmed_commit_and_query_only_its_build(self):
        plan = self.plan()
        self.assertEqual(plan['target']['url'], TARGET)
        self.assertEqual(plan['target']['branch'], BRANCH)
        self.assertIn('docs/.nojekyll', plan['changes']['added'])
        self.assertEqual(plan['changes']['removed'], [])
        self.assertNotIn('/graphql', self.remote.requests)
        for invalid in (dict(confirmed=False), dict(repository='other/project')):
            with self.assertRaises(ValueError):
                self.apply(plan, **invalid)
        self.assertEqual(self.remote.updates, [])
        result = self.apply(plan)
        self.assertEqual((result['stage'], result['commit']), ('committed', self.remote.head))
        self.assertEqual(self.remote.updates[0]['expectedHeadOid'], plan['target']['head'])
        self.assertEqual(self.remote.files[OTHER], b'Existing user data')
        self.assertIn(('href="' + TARGET + '"').encode(), self.remote.files['docs/index.html'])
        self.assertIn((TARGET + 'guide.html').encode(), self.remote.files['docs/sitemap.xml'])
        self.assertEqual(self.apply(plan), result)
        self.assertEqual(len(self.remote.updates), 1)
        self.remote.builds = [dict(id=100, commit='f' * 40, status='built'),
                              dict(id=99, commit=result['commit'], status='building')]
        raw = dict(plan=plan['id'], token=TOKEN)
        self.assertEqual(github_pages.refresh(self.store, self.project['id'], raw)['build'], 'building')
        self.remote.builds[1]['status'] = 'built'
        self.assertEqual(github_pages.refresh(self.store, self.project['id'], raw)['build'], 'built')
        with self.store.connect() as db:
            self.assertEqual(site_center.publish_status(db, self.project['id']), ('published', 'GitHub Pages'))
            self.assertNotIn(TOKEN, json.dumps([dict(row) for row in db.execute('SELECT * FROM github_page_jobs')]))

        def public(url, types, limit, status_chain, **options):
            status_chain.append(200)
            name = urlsplit(url).path.removeprefix('/example-web/') or 'index.html'
            return self.remote.files['docs/' + name], url, 'utf-8'

        with patch('deployment_checks.fetch_resource', side_effect=public):
            inspected = github_pages.verify(self.store, self.project['id'], plan['id'])
        self.assertEqual([(row['path'], row['state']) for row in inspected['verification']['pages']],
                         [('/example-web/', 'verified'), ('/example-web/guide.html', 'verified')])

    def test_changed_branch_and_unmanaged_path_are_blocked_before_writing(self):
        plan = self.plan()
        self.remote.head = fake_oid('external update')
        with self.assertRaises(Conflict):
            self.apply(plan)
        self.remote.files['docs/index.html'] = b'Existing user page'
        with self.assertRaises(Conflict):
            self.plan()
        del self.remote.files['docs/index.html']
        del self.remote.files[OTHER]
        self.remote.files['docs'] = b'Existing file with a directory name'
        with self.assertRaises(Conflict):
            self.plan()
        self.remote.build_type = 'workflow'
        with self.assertRaises(ValueError):
            self.plan()
        self.assertEqual(self.remote.updates, [])

    def test_reconcile_after_lost_response_does_not_resend_the_commit(self):
        plan = self.plan()
        self.remote.disconnect = True
        self.assertEqual(self.apply(plan)['stage'], 'unknown')
        self.assertEqual(self.apply(plan)['stage'], 'unknown')
        status = github_pages.refresh(self.store, self.project['id'], dict(plan=plan['id'], token=TOKEN))
        self.assertEqual((status['stage'], status['commit']), ('committed', self.remote.head))
        self.assertEqual(len(self.remote.updates), 1)
        with make_server(self.root) as restarted, restarted.store.connect() as db:
            self.assertEqual(github_pages.history(db, self.project['id'])[0]['commit'], self.remote.head)

    def test_committed_rollback_restores_previous_managed_files_and_keeps_unrelated_changes(self):
        first = self.apply(self.plan())
        original = self.remote.files['docs/index.html']
        self.project = self.store.save(self.project['id'], dict(self.project, title='Updated title', pages=[]),
                                       self.project['revision'])
        second = self.apply(self.plan())
        self.assertNotIn('docs/guide.html', self.remote.files)
        self.remote.files[OTHER] = b'Other external changes'
        with self.assertRaises(Conflict):
            github_pages.prepare_rollback(self.store, self.project, dict(plan=first['id'], token=TOKEN))
        rollback = github_pages.prepare_rollback(self.store, self.project, dict(plan=second['id'], token=TOKEN))
        self.assertIn('docs/guide.html', rollback['changes']['added'])
        self.assertEqual(rollback['operation'], 'rollback')
        result = self.apply(rollback)
        self.assertEqual(result['stage'], 'committed')
        self.assertEqual(self.remote.files['docs/index.html'], original)
        self.assertEqual(self.remote.files[OTHER], b'Other external changes')

    def test_root_source_keeps_docs_intact_and_custom_domain_is_tied_to_pages(self):
        self.remote.folder = '/'
        plan = self.plan()
        self.assertIn('index.html', plan['changes']['added'])
        self.assertTrue(all(not name.startswith('docs/') for name in plan['changes']['added']))
        self.apply(plan)
        self.assertEqual(self.remote.files[OTHER], b'Existing user data')
        self.assertEqual(github_pages.pages_url(dict(html_url='https://docs.example.net/',
                                                   cname='docs.example.net'), REPOSITORY),
                         'https://docs.example.net/')
        with self.assertRaises(ValueError):
            github_pages.pages_url(dict(html_url='https://docs.example.net/', cname='elsewhere.example.net'), REPOSITORY)

    def test_migration_uses_saved_static_bytes_and_checks_github_project_subpath(self):
        source = 'https://old.example.org'
        self.project = self.store.save(self.project['id'], dict(self.project, base=source), self.project['revision'])
        migration = site_migration.prepare(self.store, self.project, dict(
            revision=self.project['revision'], target=TARGET))
        with self.store.connect() as db:
            bundle = site_migration.get_row(db, self.project['id'], migration['id'], include_bundle=True)['bundle']
        with ZipFile(BytesIO(bundle)) as archive:
            original = {name.removeprefix('site/'): archive.read(name)
                        for name in archive.namelist() if name.startswith('site/')}
        plan = github_pages.prepare(self.store, self.project, dict(
            repository=REPOSITORY, token=TOKEN, revision=self.project['revision'], migration=migration['id']))
        self.assertEqual(plan['migration'], migration['id'])
        result = self.apply(plan)
        self.assertEqual(result['stage'], 'committed')
        self.assertIn(source.encode(), self.remote.files['docs/index.html'])
        self.assertNotIn('docs/backup/project.zip', self.remote.files)
        self.assertNotIn('docs/migration.json', self.remote.files)
        for name, content in original.items():
            self.assertEqual(self.remote.files['docs/' + name], content)

        def public(url, types, limit, status_chain=None, **options):
            self.assertTrue(url.startswith(TARGET))
            if status_chain is not None:
                status_chain.append(200)
            return self.remote.files['docs/' + (url.removeprefix(TARGET) or 'index.html')], url, 'utf-8'

        with (patch('deployment_checks.fetch_resource', side_effect=public),
              patch('site_migration.fetch_resource', side_effect=public)):
            verification = site_migration.verify(self.store, self.project['id'], migration['id'])
        self.assertTrue(verification['ready'])
        self.assertEqual(verification['pages'][0]['path'], '/example-web/')

    def test_saved_pages_status_is_available_to_project_scoped_mcp_reader(self):
        result = self.apply(self.plan())
        root = Path(__file__).resolve().parents[1]
        params = StdioServerParameters(command=sys.executable, cwd=str(root),
            args=[str(root / 'mcp_server.py'), '--data', self.root, '--project', self.project['id']])

        async def check():
            async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
                await session.initialize()
                reply = await session.call_tool('get_deployment_status', {'project_id': self.project['id'], 'provider': 'github'})
                self.assertFalse(reply.isError)
                self.assertIn(result['commit'], str(reply))
                self.assertNotIn(TOKEN, str(reply))
                other = next(row['id'] for row in self.store.list() if row['id'] != self.project['id'])
                denied = await session.call_tool('get_deployment_status', {'project_id': other, 'provider': 'github'})
                self.assertTrue(denied.isError)

        asyncio.run(check())
