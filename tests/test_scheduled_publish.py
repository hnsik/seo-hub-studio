from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import os

from app import make_server
import deployment_checks
from schedule_credentials import dpapi
from scheduled_publish import LEASE_SECONDS, RUN_WINDOW, Scheduler
from storage import Conflict


class ScheduledPublicationTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        server = self.enterContext(make_server(directory))
        self.store = server.store
        self.project = self.store.get(self.store.list()[0]['id'])
        self.now = 1_800_000_000
        self.scheduler = Scheduler(self.store, clock=lambda: self.now)

    def plan(self, **overrides):
        raw = dict(id=self.project['id'], revision=self.project['revision'], provider='vercel',
                   due=self.now + 120, mode='preview', target='prj_test', check_after_publish=True)
        return self.scheduler.plan(dict(raw, **overrides))

    def request(self, plan, **options):
        return dict(id=plan['studio_id'], provider=plan['provider'], schedule=plan['id'], **options)

    def confirm(self, plan):
        return self.scheduler.confirm(self.request(plan, confirmed=True, token='sample-token-only'))

    def get(self, plan):
        data = self.scheduler.history(self.request(plan))
        return next(job for job in data['jobs'] if job['id'] == plan['id'])

    def advance(self, plan):
        self.now = plan['due']
        return self.scheduler.claim()

    def test_plan_and_confirmation_are_bound_to_project_destination_and_time(self):
        with patch('publishing.api_request') as network:
            plan = self.plan()
            with self.assertRaises(ValueError):
                self.scheduler.confirm(self.request(plan, token='sample-token-only'))
            accepted = self.confirm(plan)
            duplicate = self.scheduler.confirm(self.request(plan, confirmed=True, token='different-token'))
            self.assertEqual(duplicate, accepted)
            network.assert_not_called()
        self.assertEqual(plan['state'], 'planned')
        self.assertEqual(accepted['state'], 'waiting')
        self.assertEqual(accepted['target']['target'], 'prj_test')
        self.assertIsNone(self.scheduler.claim())
        with self.assertRaises(KeyError):
            self.scheduler.cancel(dict(self.request(plan), id='another-project'))
        self.assertNotIn('sample-token-only', str(self.get(plan)))
        with self.store.connect() as db:
            row = db.execute('SELECT credential FROM scheduled_publications WHERE id=?', (plan['id'],)).fetchone()
            if os.name == 'nt':
                self.assertNotIn(b'sample-token-only', row['credential'])
            else:
                self.assertIsNone(row['credential'])
        self.assertEqual(self.scheduler.cancel(self.request(plan))['state'], 'cancelled')
        self.assertIsNone(self.advance(plan))

    def test_material_restriction_blocks_confirmation_and_late_network_submission(self):
        import compliance
        from test_compliance import finding

        first, later = self.plan(), self.plan(due=self.now + 121)
        self.confirm(first)
        job = self.advance(first)
        def verify(*_args):
            with self.store.connect() as db:
                compliance.record(db, self.project['id'], finding(self.project))
            return 'scheduled'
        with patch('publishing.verify_target', side_effect=verify), patch('publishing.submit') as submit:
            self.scheduler.execute(job)
            submit.assert_not_called()
        self.assertEqual(self.get(first)['state'], 'restricted')
        with self.assertRaises(compliance.Restricted):
            self.confirm(later)
        self.assertEqual(self.get(later)['state'], 'planned')

    def test_ready_deployment_is_recorded_once_and_queued_for_verification(self):
        plan = self.plan()
        self.confirm(plan)
        job = self.advance(plan)
        self.assertEqual(job['id'], plan['id'])
        self.assertIsNone(self.scheduler.claim())

        def submit(token, team, target, name, mode, domain, files):
            self.assertEqual((token, target, mode), ('sample-token-only', 'prj_test', 'preview'))
            self.assertIn('vercel.json', [entry['file'] for entry in files])
            self.assertEqual(self.get(plan)['state'], 'sending')
            with self.assertRaises(Conflict):
                self.scheduler.cancel(self.request(plan))
            return dict(id='dpl_scheduled', status='READY', url='https://scheduled.vercel.app', mode=mode)

        with (patch('publishing.verify_target', return_value='scheduled'),
              patch('publishing.submit', side_effect=submit) as sent):
            self.scheduler.execute(job)
            self.assertIsNone(self.scheduler.claim())
        sent.assert_called_once()
        saved = self.get(plan)
        self.assertEqual((saved['state'], saved['deployment']), ('sent', 'dpl_scheduled'))
        with self.store.connect() as db:
            history = deployment_checks.history(db, dict(provider='vercel', id=self.project['id'],
                deployment='dpl_scheduled', include_automatic=True))
        self.assertEqual(history, {'reports': [], 'automatic': 'queued'})

    def test_changed_project_or_generated_files_cannot_be_sent(self):
        stale = self.plan()
        self.confirm(stale)
        self.project = self.store.save(self.project['id'], dict(self.project, name='Edited'), self.project['revision'])
        different_files = self.plan()
        self.confirm(different_files)
        self.now = stale['due']
        with (patch('publishing.deployment_files', return_value=[dict(file='index.html', data='changed')]),
              patch('publishing.verify_target') as network):
            self.scheduler.execute(self.scheduler.claim())
            self.scheduler.execute(self.scheduler.claim())
        network.assert_not_called()
        self.assertEqual(self.get(stale)['message'], 'Сохранённая ревизия изменилась.')
        self.assertIn('Файлы сборки изменились', self.get(different_files)['message'])

    def test_expired_and_ambiguous_jobs_never_resend(self):
        expired = self.plan()
        self.confirm(expired)
        self.now = expired['due'] + RUN_WINDOW
        self.assertIsNone(self.scheduler.claim())
        self.assertEqual(self.get(expired)['state'], 'missed')

        uncertain = self.plan()
        self.confirm(uncertain)
        with (patch('publishing.verify_target', return_value='scheduled'),
              patch('publishing.submit', side_effect=TimeoutError) as sent):
            self.scheduler.execute(self.advance(uncertain))
        sent.assert_called_once()
        self.assertEqual(self.get(uncertain)['state'], 'unknown')
        self.now += LEASE_SECONDS + 1
        self.assertIsNone(self.scheduler.claim())

        interrupted = self.plan()
        self.confirm(interrupted)
        self.scheduler.begin_send(self.advance(interrupted))
        self.now += LEASE_SECONDS + 1
        self.assertIsNone(self.scheduler.claim())
        self.assertEqual(self.get(interrupted)['state'], 'unknown')

    def test_cancelling_during_preflight_prevents_submission(self):
        plan = self.plan()
        self.confirm(plan)

        def verify(*_):
            self.scheduler.cancel(self.request(plan))
            return 'scheduled'

        with patch('publishing.verify_target', side_effect=verify), patch('publishing.submit') as network:
            self.scheduler.execute(self.advance(plan))
        network.assert_not_called()
        self.assertEqual(self.get(plan)['state'], 'cancelled')

    def test_cloudflare_uses_verified_preview_and_publication_boundary(self):
        plan = self.plan(provider='cloudflare', account='b' * 32, project='site-preview')
        self.confirm(plan)
        result = dict(id='00aabbcc-1122-3344-5566-778899aabbcc', environment='preview',
                      latest_stage=dict(status='success', name='deploy'), url='https://hash.site-preview.pages.dev/')

        def provider(method, path, *_args):
            if method == 'GET' and path.endswith('/upload-token'):
                return {'jwt': 'sample-upload-token'}
            if method == 'GET':
                return {'name': 'site-preview', 'production_branch': 'main'}
            if path == '/pages/assets/check-missing':
                return []
            self.assertTrue(path.endswith('/deployments'), path)
            self.assertEqual(self.get(plan)['state'], 'sending')
            return result

        with patch('cloudflare_pages.api', side_effect=provider) as requests:
            self.scheduler.execute(self.advance(plan))
        self.assertEqual(requests.call_count, 4)
        self.assertEqual(self.get(plan)['deployment'], result['id'])

    def test_new_scheduler_uses_protected_token_or_leaves_memory_job_to_its_owner(self):
        plan = self.plan()
        self.confirm(plan)
        self.now = plan['due']
        other = Scheduler(self.store, clock=lambda: self.now)
        row = other.claim()
        if os.name != 'nt':
            self.assertIsNone(row)
            self.assertEqual(self.scheduler.claim()['id'], plan['id'])
            return
        self.assertEqual(row['id'], plan['id'])
        self.assertEqual(other.credentials.get(row), 'sample-token-only')
        protected = dpapi(b'example-token', b'correct-purpose', protect=True)
        with self.assertRaises(OSError):
            dpapi(protected, b'another-purpose', protect=False)
        self.assertEqual(dpapi(protected, b'correct-purpose', protect=False), b'example-token')
