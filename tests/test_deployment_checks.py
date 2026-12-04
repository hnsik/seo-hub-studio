from base64 import b64decode
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from app import make_server
import cloudflare_pages
import deployment_checks
import deployment_manifest
from importer import RedirectOutsideOrigin, fetch_resource
from pages import change_page
from presets import block, project
import publishing


class DeploymentCheckTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.server = self.enterContext(make_server(self.root))
        self.store = self.server.store
        self.project = self.store.create(dict(project('Deployment check', '', '#101827', '#ffffff',
            [block('hero', 'Heading')]), base='https://published.example.org/'))

    def add_page(self, site, slug):
        return change_page(self.store, dict(id=site['id'], revision=site['revision'],
                                          action='create', slug=slug, name=slug.title()))

    def record_vercel(self, site):
        with self.store.connect() as db:
            return publishing.record(db, site, dict(id='dpl_test', status='READY',
                url='https://fixed.vercel.app', mode='production', domain='published.example.org'), 'prj_test', '')

    def test_production_checks_saved_revision_on_both_addresses(self):
        site = self.add_page(self.project, 'guide')
        record = self.record_vercel(site)
        self.add_page(site, 'updated')
        files = {entry['file']: b64decode(entry['data'])
                 for entry in publishing.deployment_files(site, self.store.assets, True)}

        def response(url, types, limit, *, time_limit, status_chain, same_origin):
            self.assertTrue(same_origin)
            parsed = urlsplit(url)
            status_chain.append(200)
            page = parsed.path[1:] or 'index.html'
            if parsed.hostname == 'published.example.org' and page == 'guide.html':
                page = 'index.html'
            return files[page], url, 'utf-8'

        request = dict(provider='vercel', id=site['id'], deployment=record['id'], url='https://unused.example.org')
        with patch('deployment_checks.fetch_resource', side_effect=response) as network:
            report = deployment_checks.run(self.store, request)
        self.assertEqual(report['revision'], site['revision'])
        self.assertEqual(report['page_count'], 2)
        self.assertEqual([(scope['kind'], scope['counts']) for scope in report['scopes']],
                         [('deployment', {'verified': 2}), ('domain', {'verified': 1, 'unexpected': 1})])
        self.assertEqual({call.args[0] for call in network.call_args_list}, {
            'https://fixed.vercel.app/', 'https://fixed.vercel.app/guide.html',
            'https://published.example.org/', 'https://published.example.org/guide.html',
        })
        with make_server(self.root) as reopened, reopened.store.connect() as db:
            self.assertEqual(deployment_checks.history(db, request), [report])

    def test_legacy_deployment_checks_reachability_without_claiming_revision_match(self):
        site = self.add_page(self.project, 'guide')
        record = self.record_vercel(site)
        with self.store.connect() as db:
            db.execute("DELETE FROM deployment_manifests WHERE deployment=?", (record['id'],))
        request = dict(provider='vercel', id=site['id'], deployment=record['id'])

        def reachable(url, types, limit, *, time_limit, status_chain, same_origin):
            status_chain.extend([301, 200] if url.endswith('/guide.html') else [200])
            return b'<title>Legacy</title>', url.removesuffix('.html'), 'utf-8'

        with patch('deployment_checks.fetch_resource', side_effect=reachable):
            report = deployment_checks.run(self.store, request)
        self.assertFalse(report['markers'])
        self.assertEqual(report['scopes'][0]['counts'], {'reachable': 2})
        self.assertEqual(report['scopes'][0]['rows'][1]['chain'], [301, 200])

    def test_cloudflare_preview_records_protected_access_and_rejects_other_project(self):
        site = self.project
        with self.store.connect() as db:
            record = cloudflare_pages.record(db, site, dict(id='00aabbcc-1122-3344-5566-778899aabbcc',
                status='SUCCESS', url='https://ab12.demo.pages.dev/', account='a' * 32, project='demo', branch='preview'))
        files = cloudflare_pages.files_for(site, self.store.assets)
        manifest, = deployment_manifest.pages(site, markers=True)
        self.assertIn(manifest['marker'].encode(), files['index.html'])

        def refused(url, types, limit, *, time_limit, status_chain, same_origin):
            status_chain.append(403)
            raise ValueError('HTTP 403')

        request = dict(provider='cloudflare', id=site['id'], deployment=record['id'])
        with patch('deployment_checks.fetch_resource', side_effect=refused) as network:
            report = deployment_checks.run(self.store, request)
            with self.assertRaises(KeyError):
                deployment_checks.run(self.store, dict(request, id='different'))
        self.assertEqual(network.call_count, 1)
        self.assertEqual(report['scopes'][0]['counts'], {'protected': 1})

    def test_same_origin_check_does_not_follow_a_redirect_to_another_public_site(self):
        response = Mock(status=302)
        response.getheader.return_value = 'http://other.example.org/'
        with patch('importer.resolve_public', return_value='1.1.1.1') as lookup:
            with patch('importer.HTTPConnection') as connection:
                connection.return_value.getresponse.return_value = response
                chain = []
                with self.assertRaises(RedirectOutsideOrigin):
                    fetch_resource('http://example.org/', None, 0, same_origin=True, status_chain=chain)
        self.assertEqual(chain, [302])
        self.assertEqual(lookup.call_count, 1)
        self.assertEqual(connection.call_count, 1)

    def test_automatic_check_survives_restart_waits_for_ready_and_saves_once(self):
        site = self.add_page(self.project, 'guide')
        with self.store.connect() as db:
            waiting = publishing.record(db, site, dict(id='dpl_auto', status='BUILDING', url=''), 'prj_test', '')
            deployment_checks.schedule(db, 'vercel', waiting)
        request = dict(provider='vercel', id=site['id'], deployment=waiting['id'], include_automatic=True)
        self.assertIsNone(deployment_checks.claim(self.store, int(time())))
        with make_server(self.root) as reopened, reopened.store.connect() as db:
            self.assertEqual(deployment_checks.history(db, request), {'reports': [], 'automatic': 'waiting'})
            ready = publishing.update(db, waiting, dict(status='READY', url='https://fixed.vercel.app'))
            deployment_checks.activate(db, 'vercel', ready)
        now = int(time())
        old_job = deployment_checks.claim(self.store, now)
        self.assertIsNotNone(old_job)
        self.assertIsNone(deployment_checks.claim(self.store, now))
        job = deployment_checks.claim(self.store, now + deployment_checks.LEASE_SECONDS)
        self.assertNotEqual(job['lease'], old_job['lease'])

        def public_html(url, *_args, status_chain, **_kwargs):
            status_chain.append(200)
            return b'<h1>Published page</h1>', url, 'utf-8'

        with patch('deployment_checks.fetch_resource', side_effect=public_html) as network:
            report = deployment_checks.evaluate(self.store, job)
        self.assertEqual(network.call_count, 2)
        deployment_checks.complete(self.store, old_job, report)
        deployment_checks.complete(self.store, job, report)
        deployment_checks.complete(self.store, job, report)
        with self.store.connect() as db:
            deployment_checks.schedule(db, 'vercel', ready)
            state = deployment_checks.history(db, request)
        self.assertEqual(state['automatic'], 'complete')
        self.assertEqual(state['reports'], [dict(report, source='automatic')])
        self.assertIsNone(deployment_checks.claim(self.store, now + deployment_checks.LEASE_SECONDS * 2))

    def test_automatic_check_skips_failed_cloudflare_deployment(self):
        with self.store.connect() as db:
            saved = cloudflare_pages.record(db, self.project, dict(id='00aabbcc-1122-3344-5566-778899aabbcc',
                status='ACTIVE', url='', account='a' * 32, project='demo', branch='preview'))
            deployment_checks.schedule(db, 'cloudflare', saved)
            failed = cloudflare_pages.update(db, saved, dict(status='FAILURE', url=''))
            deployment_checks.activate(db, 'cloudflare', failed)
            queue = deployment_checks.history(db, dict(provider='cloudflare', id=self.project['id'],
                deployment=saved['id'], include_automatic=True))
        self.assertEqual(queue, {'reports': [], 'automatic': 'unavailable'})
        self.assertIsNone(deployment_checks.claim(self.store, int(time())))
