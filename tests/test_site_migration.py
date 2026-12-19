from hashlib import sha256
from io import BytesIO
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit
from zipfile import ZipFile

from app import make_server
import analytics
from backup import read_backup
from presets import block, project
import site_migration
from storage import Conflict
from test_image_processing import raster_fixture

SOURCE = 'https://old.example.org'
TARGET = 'https://new.example.net'


def migration_project():
    site = project('Migration sample', 'Portable static site', '#112233', '#6644cc', [
        block('hero', 'Migration sample'), block('text', 'Guide', 'Text from the previous host.'),
    ])
    site.update(base=SOURCE, page_code=dict(html='<p id="source-fragment">Source code</p>', css='', js=''),
                pages=[dict(slug='guide', name='Guide', lang='en', title='Guide', description='Guide description',
                            blocks=[block('hero', 'Guide')])])
    return site


class SiteMigrationTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        server = self.enterContext(make_server(self.root))
        self.store = server.store
        site = migration_project()
        png = raster_fixture()
        self.asset = sha256(png).hexdigest() + '.png'
        (self.store.assets / self.asset).write_bytes(png)
        site['blocks'][0].update(image=self.asset, alt='Portable image')
        self.project = self.store.create(site)
        with self.store.connect() as db:
            analytics.record_connection(db, self.project['id'], 'ga4', '321456', '2026-10-14T10:00:00+00:00', 'ok')

    def prepare(self, target=TARGET):
        return site_migration.prepare(self.store, self.project, dict(revision=self.project['revision'], target=target))

    def bundle(self, plan):
        with self.store.connect() as db:
            return site_migration.get_row(db, self.project['id'], plan['id'], include_bundle=True)['bundle']

    def test_creates_portable_package_without_contacting_or_changing_either_host(self):
        with patch('site_migration.fetch_resource') as network:
            plan = self.prepare()
        network.assert_not_called()
        self.assertEqual(plan['analytics'], [dict(provider='ga4', target='321456')])
        with ZipFile(BytesIO(self.bundle(plan))) as migration:
            manifest = json.loads(migration.read('migration.json'))
            self.assertEqual(manifest, plan)
            html = migration.read('site/index.html').decode()
            self.assertIn(SOURCE + '/', html)
            self.assertNotIn(TARGET, html)
            self.assertIn('Source code', html)
            self.assertIn(plan['pages'][0]['marker'], html)
            self.assertIn('/guide.html', migration.read('site/sitemap.xml').decode())
            self.assertIn(SOURCE + '/sitemap.xml', migration.read('site/robots.txt').decode())
            self.assertIn('Откат', migration.read('CUTOVER.txt').decode())
            source, files, _ = read_backup(migration.read('backup/project.zip'))
            self.assertEqual(source['base'], SOURCE)
            self.assertIn('source-fragment', source['page_code']['html'])
            self.assertEqual(files[self.asset], migration.read('site/assets/' + self.asset))
        self.assertEqual(self.store.get(self.project['id']), self.project)

    def test_verification_rejects_mismatched_revision_and_saves_only_for_current_project(self):
        plan = self.prepare()
        with ZipFile(BytesIO(self.bundle(plan))) as bundle:
            served = {name.removeprefix('site/'): bundle.read(name)
                      for name in bundle.namelist() if name.startswith('site/')}

        def static(url, types, limit, status_chain=None, **options):
            self.assertTrue(options['same_origin'])
            self.assertTrue(url.startswith(TARGET + '/'))
            if status_chain is not None:
                status_chain.append(200)
            name = urlsplit(url).path.lstrip('/') or 'index.html'
            return served[name], url, 'utf-8'

        with (patch('deployment_checks.fetch_resource', side_effect=static),
              patch('site_migration.fetch_resource', side_effect=static),
              patch('link_checks.public_status', return_value=dict(status='ok', chain=[200]))):
            report = site_migration.verify(self.store, self.project['id'], plan['id'])
            self.assertTrue(report['ready'])
            self.assertTrue(report['https_verified'])
            self.assertEqual([page['state'] for page in report['pages']], ['verified', 'verified'])
            served['guide.html'] = served['guide.html'].replace(plan['pages'][1]['marker'].encode(), b'wrong')
            report = site_migration.verify(self.store, self.project['id'], plan['id'])
            self.assertFalse(report['ready'])
            self.assertEqual(report['pages'][1]['state'], 'unexpected')
        with make_server(self.root) as reopened, reopened.store.connect() as db:
            self.assertEqual(site_migration.plan_history(db, self.project['id'])[0]['verification'], report)
            other = next(row['id'] for row in reopened.store.list() if row['id'] != self.project['id'])
            with self.assertRaises(KeyError):
                site_migration.get_row(db, other, plan['id'], include_bundle=True)
        changed = dict(self.project, title='Updated')
        self.store.save(self.project['id'], changed, self.project['revision'])
        with patch('site_migration.check_page') as network, self.assertRaises(Conflict):
            site_migration.verify(self.store, self.project['id'], plan['id'])
        network.assert_not_called()

    def test_public_https_target_is_required_and_must_differ_from_source(self):
        for target in ('http://new.example.net', 'https://127.0.0.1', SOURCE, TARGET + '/nested'):
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.prepare(target)

    def test_optional_dns_snapshot_is_read_only_and_excludes_access_token_from_bundle(self):
        token = 'sample-token-secret'
        settings = dict(zone='example.org', zone_id='a' * 32, token=token, name='other.example.org')
        response = dict(zone='example.org', zone_id=settings['zone_id'], name='old.example.org',
                        records=[dict(type='A', name='old.example.org', content='192.0.2.10', ttl=60)])
        with patch('dns_manager.read', return_value=response) as provider:
            plan = site_migration.prepare(self.store, self.project, dict(
                revision=self.project['revision'], target=TARGET, dns=settings))
        provider.assert_called_once_with(dict(settings, name='old.example.org'))
        self.assertEqual(plan['dns'], dict(zone='example.org', name='old.example.org', count=1))
        with ZipFile(BytesIO(self.bundle(plan))) as pack:
            self.assertEqual(json.loads(pack.read('backup/dns.json')), response)
            self.assertNotIn(token.encode(), pack.read('migration.json'))

    def test_link_batches_continue_saved_evidence_without_repeating_target_checks(self):
        links = [dict(kind='external', target='https://one.example.org/'), dict(kind='external', target='https://two.example.net/')]
        with patch('link_checks.inventory', return_value=(links, 2)):
            plan = self.prepare()
        with (patch('site_migration.link_checks.NETWORK_BATCH', 1),
              patch('site_migration.check_page', return_value=dict(state='verified', chain=[200])) as page,
              patch('site_migration.check_document', return_value=dict(state='verified')) as document,
              patch('site_migration.link_checks.public_status', return_value=dict(status='ok', chain=[200])) as external):
            initial = site_migration.verify(self.store, self.project['id'], plan['id'])
            self.assertFalse(initial['ready'])
            self.assertEqual(initial['checked_links'], 1)
            result = site_migration.verify(self.store, self.project['id'], plan['id'], offset=1)
            self.assertTrue(result['ready'])
            self.assertEqual([row['address'] for row in result['links']], [row['target'] for row in links])
            with self.assertRaises(Conflict):
                site_migration.verify(self.store, self.project['id'], plan['id'], offset=1)
        self.assertEqual((page.call_count, document.call_count, external.call_count), (2, 2, 2))
