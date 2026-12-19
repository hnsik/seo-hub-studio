from contextlib import closing
from pathlib import Path
from sqlite3 import connect
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import make_server
import cloudflare_pages
import cloudflare_production
import deployment_checks
from site_center import publish_status
from storage import Conflict
from test_cloudflare import CREDENTIALS, IDENT
from test_site_migration import migration_project

OLDER = 'ab010024-69b5-419c-8d64-1f97aea110cb'
OTHER = '656a410e-da10-4e21-b6c5-354f54312c47'
DOMAIN = 'existing-site.pages.dev'
CUSTOM_DOMAIN = 'site.example.org'
PROJECT_PATH = f'/accounts/{CREDENTIALS["account"]}/pages/projects/{CREDENTIALS["project"]}'


def deployment(ident, status='success', stage='deploy'):
    return dict(id=ident, environment='production', url='https://version.' + DOMAIN,
                latest_stage={'name': stage, 'status': status})


class CloudflareProductionService:
    def __init__(self):
        self.active = OLDER
        self.branch = 'main'
        self.status = 'success'
        self.latest = None
        self.domain_status = 'active'
        self.uploads = []
        self.changes = []
        self.result = None
        self.drop_reply = False
        self.on_upload = None

    def __call__(self, method, path, token, body=None, *args, **options):
        if path == PROJECT_PATH and method == 'GET':
            return dict(name=CREDENTIALS['project'], production_branch=self.branch,
                        subdomain=DOMAIN, domains=[CUSTOM_DOMAIN], canonical_deployment=deployment(self.active),
                        latest_deployment=self.latest)
        if path == PROJECT_PATH + '/domains/' + CUSTOM_DOMAIN and method == 'GET':
            return {'name': CUSTOM_DOMAIN, 'status': self.domain_status}
        if path == PROJECT_PATH + '/upload-token' and method == 'GET':
            return {'jwt': 'test.upload.jwt'}
        if path == '/pages/assets/check-missing' and method == 'POST':
            return body['hashes']
        if path == '/pages/assets/upload' and method == 'POST':
            self.uploads.extend(body)
            if self.on_upload:
                self.on_upload()
            return None
        if path == '/pages/assets/upsert-hashes' and method == 'POST':
            return None
        prefix = PROJECT_PATH + '/deployments'
        if path == prefix and method == 'POST':
            self.changes.append(('deploy', body))
            self.result = deployment(IDENT, self.status)
            metadata = body.split(b'name="commit_message"\r\n\r\n', 1)[-1].split(b'\r\n')[0].decode()
            self.result['deployment_trigger'] = dict(metadata={'commit_message': metadata})
            if self.status == 'success':
                self.active = IDENT
            if self.drop_reply:
                raise ValueError('fixture socket closed')
            return self.result
        if path == prefix + '?env=production' and method == 'GET':
            decoy = dict(deployment(OTHER), deployment_trigger=dict(metadata={'commit_message': 'another operation'}))
            return [decoy, self.result] if self.result else [decoy]
        if path == prefix + '/' + IDENT and method == 'GET':
            return self.result
        if path == prefix + '/' + IDENT + '/history/logs' and method == 'GET':
            return {'data': [{'ts': '2026-11-27T00:00:00Z', 'line': 'Site deployed'}]}
        if path == prefix + '/' + OLDER and method == 'GET':
            return deployment(OLDER)
        if path == prefix + '/' + OLDER + '/rollback' and method == 'POST':
            self.changes.append(('rollback', OLDER))
            self.active = OLDER
            if self.drop_reply:
                raise ValueError('fixture socket closed')
            return deployment(OLDER)
        raise AssertionError((method, path))


class CloudflareProductionTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        server = make_server(directory, port=0)
        self.addCleanup(server.server_close)
        self.store = server.store
        self.project = self.store.create(dict(migration_project(), name='Release sample', base='https://' + CUSTOM_DOMAIN))
        self.service = CloudflareProductionService()
        self.enterContext(patch('cloudflare_pages.api', side_effect=self.service))
        self.raw = dict(CREDENTIALS, id=self.project['id'], revision=self.project['revision'], domain=CUSTOM_DOMAIN)

    def plan(self, **options):
        return cloudflare_production.prepare(self.store, self.raw | options)

    def send(self, plan, **options):
        return cloudflare_production.apply(self.store, dict(self.raw, operation=plan['id'], confirm=plan['domain']) | options)

    def reconcile(self, plan):
        return cloudflare_production.reconcile(self.store, dict(self.raw, operation=plan['id']))

    def test_confirmed_publish_uses_production_branch_and_can_restore_previous_external_deploy(self):
        plan = self.plan(check_after_publish=True)
        self.assertEqual(plan['previous'], OLDER)
        self.assertEqual(plan['branch'], 'main')
        self.assertEqual(self.service.changes, [])
        self.assertEqual(self.service.uploads, [])
        with self.assertRaisesRegex(ValueError, 'подтверждения'):
            self.send(plan, confirm='wrong.example.org')
        self.assertEqual(self.send(plan)['stage'], 'accepted')
        self.assertEqual(self.send(plan)['stage'], 'accepted')
        payload = self.service.changes[0][1]
        self.assertIn(b'name="branch"\r\n\r\nmain', payload)
        self.assertNotIn(b'X-Robots-Tag: noindex', payload)
        with self.store.connect() as db:
            self.assertEqual(publish_status(db, self.project['id']), ('pending', 'Cloudflare Pages'))
        self.assertEqual(self.reconcile(plan)['stage'], 'active')
        with self.store.connect() as db:
            saved = cloudflare_pages.get(db, self.project['id'], IDENT)
            self.assertEqual(saved['mode'], 'production')
            self.assertEqual(publish_status(db, self.project['id']), ('published', 'Cloudflare Pages'))
            self.assertEqual(deployment_checks.public_origins('cloudflare', saved), [
                ('deployment', 'https://version.' + DOMAIN), ('domain', 'https://' + CUSTOM_DOMAIN)])
            self.assertEqual(db.execute('SELECT state FROM deployment_check_queue').fetchone()[0], 'queued')
            self.assertNotIn(CREDENTIALS['token'], str(cloudflare_production.history(db, self.project['id'])))
        rollback = self.plan(restore_from=plan['id'])
        self.assertEqual(rollback['deployment'], OLDER)
        self.assertEqual(self.send(rollback)['stage'], 'accepted')
        self.assertEqual(self.reconcile(rollback)['stage'], 'active')
        self.assertEqual(self.service.changes[-1], ('rollback', OLDER))
        self.assertEqual(len(self.service.changes), 2)

    def test_wrong_domain_and_production_drift_prevent_submitting(self):
        with self.assertRaisesRegex(ValueError, 'домен'):
            self.plan(domain='unrelated.example.org')
        self.service.domain_status = 'pending'
        with self.assertRaisesRegex(ValueError, 'активирован'):
            self.plan()
        plan = self.plan(domain=DOMAIN)
        self.service.on_upload = lambda: setattr(self.service, 'active', OTHER)
        outcome = self.send(plan)
        self.assertEqual(outcome['stage'], 'failed')
        self.assertIn('изменились', outcome['message'])
        self.assertEqual(self.service.changes, [])
        self.assertTrue(self.service.uploads)

    def test_lost_response_correlates_exact_operation_without_sending_twice(self):
        plan = self.plan()
        self.service.drop_reply = True
        self.assertEqual(self.send(plan)['stage'], 'unknown')
        self.assertEqual(self.send(plan)['stage'], 'unknown')
        with self.assertRaises(Conflict):
            self.send(self.plan())
        other = self.store.create(dict(migration_project(), name='Other site'))
        with self.assertRaises(KeyError):
            self.send(plan, id=other['id'])
        outcome = self.reconcile(plan)
        self.assertEqual((outcome['stage'], outcome['deployment']), ('active', IDENT))
        self.assertEqual(len(self.service.changes), 1)
        rollback = self.plan(restore_from=plan['id'])
        self.assertEqual(self.send(rollback)['stage'], 'unknown')
        self.assertEqual(self.reconcile(rollback)['stage'], 'active')

    def test_active_and_failed_builds_have_distinct_states(self):
        plan = self.plan()
        self.service.status = 'active'
        self.assertEqual(self.send(plan)['stage'], 'accepted')
        self.assertEqual(self.reconcile(plan)['stage'], 'accepted')
        self.service.result['latest_stage']['status'] = 'failure'
        self.assertEqual(self.reconcile(plan)['stage'], 'failed')
        with self.store.connect() as db:
            self.assertEqual(cloudflare_pages.get(db, self.project['id'], IDENT)['status'], 'FAILURE')
        self.service.latest = deployment(OTHER, 'active')
        with self.assertRaises(Conflict):
            self.plan()

    def test_previous_preview_database_retains_rows_and_default_mode(self):
        with TemporaryDirectory() as directory, closing(connect(Path(directory) / 'previous.db')) as db, db:
            db.row_factory = None
            db.execute('''CREATE TABLE cf_deployments (id TEXT PRIMARY KEY, studio_id TEXT, revision INTEGER,
                          account TEXT, project TEXT, branch TEXT, status TEXT, url TEXT, created TEXT)''')
            db.execute('INSERT INTO cf_deployments VALUES (?,?,?,?,?,?,?,?,?)',
                       (IDENT, 'previous', 1, '0' * 32, 'existing-site', 'preview', 'SUCCESS', 'http://fixture', 'now'))
            cloudflare_pages.create_tables(db)
            cloudflare_pages.create_tables(db)
            self.assertEqual(db.execute('SELECT id,mode,domain FROM cf_deployments').fetchone(), (IDENT, 'preview', ''))
