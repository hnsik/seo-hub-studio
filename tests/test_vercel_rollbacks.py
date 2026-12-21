from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import make_server
import publishing
import vercel_rollbacks

DOMAIN = 'example.org'
TARGET = 'prj_example'
TEAM = 'team_example'
OLD = 'dpl_old'
LIVE = 'dpl_current'
TOKEN = 'test-secret-token'
PROJECT_STATUS = '/v9/projects/' + TARGET + '?rollbackInfo=true'
ALIAS = '/v4/aliases/' + DOMAIN
ROLLBACK = f'/v1/projects/{TARGET}/rollback/{OLD}'


def job(stage, requested=200):
    return dict(type='rollback', fromDeploymentId=LIVE, toDeploymentId=OLD,
                requestedAt=requested, jobStatus=stage)


class VercelEndpoint:
    def __init__(self):
        self.active = LIVE
        self.last_job = None
        self.error = None

    def __call__(self, method, path, token, team, data=None, **options):
        if (token, team) != (TOKEN, TEAM):
            raise AssertionError('The wrong Vercel scope was requested.')
        if method == 'POST' and path == ROLLBACK:
            if self.error:
                raise self.error
            self.last_job = job('pending')
            return {}
        if method == 'GET' and path == PROJECT_STATUS:
            return dict(id=TARGET, lastAliasRequest=self.last_job)
        if method == 'GET' and path.endswith('/domains/' + DOMAIN):
            return dict(name=DOMAIN, verified=True)
        if method == 'GET' and path == '/v13/deployments/' + OLD:
            return dict(id=OLD, projectId=TARGET, readyState='READY', target='production')
        if method == 'GET' and path == ALIAS:
            return dict(alias=DOMAIN, projectId=TARGET, deploymentId=self.active)
        raise AssertionError('Unexpected Vercel route: ' + path)


def save_deployment(store, project, mode='production'):
    with store.connect() as db:
        return publishing.record(db, project, dict(id=OLD, status='READY', mode=mode,
            domain=DOMAIN, url='https://old.vercel.app'), TARGET, TEAM)


class VercelRollbackTests(TestCase):
    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())
        self.server = self.enterContext(make_server(self.directory))
        self.store = self.server.store
        self.site = self.store.get(self.store.list()[0]['id'])
        self.input = dict(id=self.site['id'], deployment=OLD, token=TOKEN)

    def test_requires_domain_confirmation_and_reconciles_via_alias_and_job(self):
        save_deployment(self.store, self.site)
        endpoint = VercelEndpoint()
        with patch('publishing.api_request', side_effect=endpoint) as network:
            plan = vercel_rollbacks.prepare(self.store, self.input)
            self.assertEqual(plan['previous'], LIVE)
            self.assertTrue(all(call.args[0] == 'GET' for call in network.call_args_list))
            request = dict(operation=plan['id'], token=TOKEN, confirmed=True, confirmation=DOMAIN)
            with self.assertRaises(ValueError):
                vercel_rollbacks.run(self.store, dict(request, confirmation='other.example.org'))
            run = vercel_rollbacks.run(self.store, request)
            self.assertEqual(run['stage'], 'accepted')
            self.assertEqual(vercel_rollbacks.run(self.store, request), run)
            posts = [call for call in network.call_args_list if call.args[0] == 'POST']
            self.assertEqual(len(posts), 1)
            self.assertEqual(posts[0].args, ('POST', ROLLBACK, TOKEN, TEAM))
            self.assertTrue(posts[0].kwargs['empty_ok'])
            endpoint.last_job = job('succeeded')
            self.assertEqual(vercel_rollbacks.status(self.store, request)['stage'], 'pending')
            endpoint.active = OLD
            reconciled = vercel_rollbacks.status(self.store, request)
            self.assertEqual(reconciled['stage'], 'succeeded')
            self.assertEqual(reconciled['active'], OLD)
        with make_server(self.directory) as reopened, reopened.store.connect() as db:
            self.assertEqual(vercel_rollbacks.history(db, self.site['id']), [reconciled])
        self.assertNotIn(TOKEN, str(reconciled))
        self.assertEqual(self.store.get(self.site['id']), self.site)

    def test_new_active_deployment_blocks_stale_plan_without_post(self):
        save_deployment(self.store, self.site)
        endpoint = VercelEndpoint()
        with patch('publishing.api_request', side_effect=endpoint) as network:
            plan = vercel_rollbacks.prepare(self.store, self.input)
            endpoint.active = 'dpl_new'
            result = vercel_rollbacks.run(self.store, dict(operation=plan['id'], token=TOKEN,
                confirmation=DOMAIN, confirmed=True))
        self.assertEqual(result['stage'], 'blocked')
        self.assertTrue(all(call.args[0] == 'GET' for call in network.call_args_list))

    def test_unknown_submission_ignores_previous_job_and_replay_does_not_post(self):
        save_deployment(self.store, self.site)
        endpoint = VercelEndpoint()
        endpoint.last_job = job('succeeded', requested=100)
        endpoint.error = ValueError('Timed out')
        with patch('publishing.api_request', side_effect=endpoint) as network:
            plan = vercel_rollbacks.prepare(self.store, self.input)
            request = dict(operation=plan['id'], token=TOKEN, confirmation=DOMAIN, confirmed=True)
            self.assertEqual(vercel_rollbacks.run(self.store, request)['stage'], 'unknown')
            self.assertEqual(vercel_rollbacks.status(self.store, request)['stage'], 'unknown')
            self.assertEqual(vercel_rollbacks.run(self.store, request)['stage'], 'unknown')
            endpoint.last_job = job('failed', requested=201)
            self.assertEqual(vercel_rollbacks.status(self.store, request)['stage'], 'failed')
        self.assertEqual(sum(call.args[0] == 'POST' for call in network.call_args_list), 1)

    def test_preview_is_rejected_without_network(self):
        save_deployment(self.store, self.site, mode='preview')
        with patch('publishing.api_request') as network, self.assertRaises(ValueError):
            vercel_rollbacks.prepare(self.store, self.input)
        network.assert_not_called()

    def test_transport_combines_query_parameters_and_accepts_empty_rollback_response(self):
        with patch('publishing.HTTPSConnection') as connection:
            transport = connection.return_value
            response = transport.getresponse.return_value
            response.status = 201
            response.read.return_value = b''
            self.assertEqual(publishing.api_request('POST', ROLLBACK, TOKEN, TEAM, empty_ok=True), {})
            self.assertEqual(transport.request.call_args.args[1], ROLLBACK + '?teamId=' + TEAM)
            response.read.return_value = b'{"id":"prj_example"}'
            publishing.api_request('GET', PROJECT_STATUS, TOKEN, TEAM)
            self.assertEqual(transport.request.call_args.args[1], PROJECT_STATUS + '&teamId=' + TEAM)
