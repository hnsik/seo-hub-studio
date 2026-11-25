from base64 import b64decode
from tempfile import TemporaryDirectory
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
