from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from app import make_server
import batch_publish
from presets import block, project
import publishing


class BatchPublishTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.server = self.enterContext(make_server(self.root))
        self.store = self.server.store
        self.first, self.second, self.other = [self.store.create(dict(
            project(name, '', '#101827', '#ffffff', [block('hero', name)]),
            base=f'https://{name.lower()}.example.org/',
        )) for name in ('First', 'Second', 'Other')]
        self.setup = dict(mode='production', team='team_example', projects=[
            dict(id=item['id'], revision=item['revision'], target='prj_' + item['name'].lower(),
                 confirmation=item['name'].lower() + '.example.org')
            for item in (self.first, self.second)
        ])

    def test_production_verifies_all_targets_before_submission_and_replays_safely(self):
        with patch('publishing.api_request') as api:
            batch = batch_publish.prepare(self.store, self.setup)
            api.assert_not_called()
            self.assertEqual(batch['projects'][0]['checks']['pages'], 1)
            self.assertGreater(batch['projects'][0]['checks']['mobile']['total'], 0)
            with self.assertRaises(ValueError):
                batch_publish.run(self.store, dict(batch=batch['id'], token='sample-token'))
            api.assert_not_called()
            api.side_effect = [
                {'id': 'prj_first', 'name': 'first'}, {'name': 'first.example.org', 'verified': True},
                {'id': 'prj_second', 'name': 'second'}, {'name': 'second.example.org', 'verified': True},
                {'id': 'dpl_first', 'readyState': 'READY', 'url': 'first.vercel.app'},
                {'id': 'dpl_second', 'readyState': 'QUEUED', 'url': 'second.vercel.app'},
            ]
            request = dict(batch=batch['id'], token='sample-token', confirmed=True)
            result = batch_publish.run(self.store, request)
            enumerated = api.call_args_list
            self.assertEqual(batch_publish.run(self.store, request), result)
            self.assertEqual(api.call_args_list, enumerated)
        self.assertEqual([call.args[0] for call in enumerated], ['GET'] * 4 + ['POST'] * 2)
        self.assertEqual([call.args[-1]['project'] for call in enumerated[-2:]], ['prj_first', 'prj_second'])
        self.assertTrue(all(call.args[-1]['target'] == 'production' for call in enumerated[-2:]))
        self.assertEqual(result['stage'], 'finished')
        self.assertEqual([row['deployment']['domain'] for row in result['projects']],
                         ['first.example.org', 'second.example.org'])
        self.assertNotIn('sample-token', str(result))
        with make_server(self.root) as reopened, reopened.store.connect() as db:
            self.assertEqual(batch_publish.history(db), [result])
            self.assertEqual(publishing.list_deployments(db, self.other['id']), [])

    def test_restriction_recorded_during_preflight_stops_only_the_affected_site(self):
        import compliance
        from test_compliance import finding

        batch = batch_publish.prepare(self.store, self.setup)
        def verify(_token, _team, target, _domain):
            if target == 'prj_second':
                with self.store.connect() as db:
                    compliance.record(db, self.second['id'], finding(self.second))
            return target
        reply = dict(id='dpl_first', status='READY', url='https://first.vercel.app', mode='production')
        with patch('publishing.verify_target', side_effect=verify), patch('publishing.submit', return_value=reply) as submit:
            result = batch_publish.run(self.store, dict(batch=batch['id'], token='sample-token', confirmed=True))
            self.assertEqual([row['result'] for row in result['projects']], ['submitted', 'restricted'])
            submit.assert_called_once()
        with patch('publishing.verify_target') as network:
            again = batch_publish.prepare(self.store, self.setup)
            self.assertEqual(batch_publish.run(self.store, dict(batch=again['id'], token='sample-token', confirmed=True))['stage'], 'blocked')
            network.assert_not_called()

    def test_unverified_domain_prevents_every_deployment(self):
        batch = batch_publish.prepare(self.store, self.setup)
        with patch('publishing.api_request', side_effect=[
            {'id': 'prj_first', 'name': 'first'}, {'name': 'first.example.org', 'verified': True},
            {'id': 'prj_second', 'name': 'second'}, {'name': 'second.example.org', 'verified': False},
        ]) as api:
            result = batch_publish.run(self.store, dict(batch=batch['id'], token='sample-token', confirmed=True))
        self.assertEqual([call.args[0] for call in api.call_args_list], ['GET'] * 4)
        self.assertEqual(result['stage'], 'blocked')
        self.assertIn('Second', result['message'])

    def test_changed_revision_blocks_the_entire_package_without_api_requests(self):
        batch = batch_publish.prepare(self.store, self.setup)
        self.store.save(self.second['id'], dict(self.second, name='Second revised'), self.second['revision'])
        with patch('publishing.api_request') as api:
            result = batch_publish.run(self.store, dict(batch=batch['id'], token='sample-token', confirmed=True))
        api.assert_not_called()
        self.assertEqual(result['stage'], 'blocked')

    def test_concurrent_submission_keeps_one_attempt_and_records_ambiguous_result(self):
        batch = batch_publish.prepare(self.store, dict(self.setup, mode='preview', check_after_publish=True))
        request = dict(batch=batch['id'], token='sample-token', confirmed=True)
        sending = Event()
        release = Event()

        def submit(token, team, target, name, mode, domain, files):
            if target == 'prj_first':
                sending.set()
                if not release.wait(5):
                    raise AssertionError('Concurrent request did not reach the existing batch.')
                raise ValueError('Response lost')
            return dict(id='dpl_second', status='QUEUED', url='', mode='preview')

        with patch('publishing.verify_target', return_value='site'):
            with patch('publishing.submit', side_effect=submit) as network, ThreadPoolExecutor(max_workers=1) as worker:
                early = worker.submit(batch_publish.run, self.store, request)
                try:
                    self.assertTrue(sending.wait(5))
                    duplicate = batch_publish.run(self.store, request)
                    self.assertEqual(duplicate['projects'][0]['result'], 'sending')
                finally:
                    release.set()
                result = early.result(timeout=5)
        self.assertEqual(network.call_count, 2)
        self.assertEqual([row['result'] for row in result['projects']], ['unknown', 'submitted'])
        self.assertEqual(result['projects'][1]['deployment']['id'], 'dpl_second')
        with self.store.connect() as db:
            scheduled = db.execute('SELECT deployment,state FROM deployment_check_queue').fetchall()
        self.assertEqual([tuple(row) for row in scheduled], [('dpl_second', 'waiting')])

    def test_rejects_repeated_hosting_target(self):
        duplicate = dict(self.setup['projects'][1], target=self.setup['projects'][0]['target'])
        with patch('publishing.api_request') as api, self.assertRaises(ValueError):
            batch_publish.prepare(self.store, dict(self.setup, projects=[self.setup['projects'][0], duplicate]))
        api.assert_not_called()
