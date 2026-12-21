from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import make_server
import indexing

class IndexingTests(TestCase):
    def test_url_is_restricted_to_property(self):
        self.assertTrue(indexing.property_contains('sc-domain:example.org', 'https://www.example.org/page'))
        self.assertFalse(indexing.property_contains('sc-domain:example.org', 'https://example.org.other.test/page'))
        self.assertTrue(indexing.property_contains('https://example.org/blog/', 'https://example.org/blog/a'))
        self.assertFalse(indexing.property_contains('https://example.org/blog/', 'https://example.org/about'))

    def test_report_uses_google_scope_and_does_not_store_token(self):
        mock_result = {'inspectionResult': {'indexStatusResult': {
            'verdict': 'PASS', 'coverageState': 'Submitted and indexed', 'sitemap': ['https://example.org/sitemap.xml']
        }}}
        with patch('indexing.request', return_value=mock_result) as call:
            report = indexing.inspect({'property': 'sc-domain:example.org', 'url': 'https://example.org/page',
                                       'token': 'sample-token'})
        self.assertEqual(report['report']['verdict'], 'PASS')
        self.assertTrue(call.call_args.kwargs['inspection'])
        self.assertEqual(call.call_args.args[3]['siteUrl'], 'sc-domain:example.org')
        directory = self.enterContext(TemporaryDirectory())
        with make_server(directory) as server, server.store.connect() as db:
            indexing.save(db, 'project', report)
            self.assertEqual(indexing.history(db, 'project'), [report])
            self.assertNotIn('sample-token', str(indexing.history(db, 'project')))
            self.assertEqual(indexing.history(db, 'other'), [])


class MonitorTests(TestCase):
    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())
        self.store = self.enterContext(make_server(self.directory)).store
        original = self.store.get(self.store.list()[0]['id'])
        self.site = self.store.save(original['id'], dict(original, base='https://lake.example/'), original['revision'])
        self.raw = dict(id=self.site['id'], property='sc-domain:lake.example', revision=self.site['revision'],
                        page='index.html', url=self.site['base'], token='fixture-key')

    def monitor(self, **change):
        return indexing.monitor(self.store, dict(self.raw, **change))['pages'][0]

    def check(self, **response):
        with patch('indexing.request', return_value=dict(inspectionResult=dict(indexStatusResult=response))):
            return indexing.run(self.store, self.raw)

    def test_changes_require_comparable_evidence_for_same_url_and_property(self):
        self.assertFalse(self.monitor()['created'])
        self.check(verdict='PASS', robotsTxtState='ALLOWED', pageFetchState='NOT_FOUND')
        self.check(verdict='FAIL', robotsTxtState='DISALLOWED', pageFetchState='SUCCESSFUL')
        row = self.monitor()
        self.assertEqual([value['state'] for value in row['issues']], ['new', 'new', 'resolved'])
        self.assertTrue(row['previous'])
        self.assertFalse(self.monitor(property=self.site['base'])['created'])
        self.check(verdict='FAIL', robotsTxtState='ROBOTS_TXT_STATE_UNSPECIFIED')
        self.assertEqual([value['state'] for value in self.monitor()['issues']], ['ongoing', 'unknown'])
        self.check(verdict='NEUTRAL')
        self.assertEqual(self.monitor()['issues'][0]['state'], 'unknown')
        self.assertEqual(self.store.get(self.site['id']), self.site)

    def test_incomplete_quota_and_connection_errors_keep_last_success(self):
        from analytics import ProviderError
        from provider_errors import QuotaExhausted
        item = self.check(verdict='PASS')
        for error, text in [(QuotaExhausted('google'), 'Квота'), (ProviderError('unavailable', 'hidden'), 'Сервис')]:
            with patch('indexing.request', side_effect=error), self.assertRaises(ValueError):
                indexing.run(self.store, self.raw)
            row = self.monitor()
            self.assertIn(text, row['failure']['message'])
            self.assertEqual(row['created'], item['created'])
            self.assertNotIn('hidden', str(row))
        with self.assertRaises(ValueError):
            self.check()
        self.assertIn('Нет сведений', self.monitor()['failure']['message'])
        with self.store.connect() as db:
            self.assertEqual(indexing.history(db, self.site['id']), [item])
            self.assertNotIn(self.raw['token'], ''.join(db.iterdump()))
        self.check(verdict='FAIL')
        self.assertIsNone(self.monitor()['failure'])

    def test_stale_and_incomplete_results_are_not_reported_as_current(self):
        from datetime import datetime, timedelta, UTC
        now = datetime.now(UTC)
        for days, stale in [(6, False), (7, True), (-1, True)]:
            sample = dict(report=dict(verdict='PASS'), created=(now - timedelta(days=days)).isoformat())
            self.assertEqual(indexing.compare(dict(url=self.site['base']), [sample], now)['stale'], stale)
        self.assertTrue(indexing.compare(dict(url=''), [dict(created='invalid')], now)['stale'])

    def test_cannot_spend_quota_for_wrong_page_or_revision_and_race_is_rejected(self):
        from storage import Conflict
        with patch('indexing.request') as call:
            for options in [dict(page='other.html'), dict(url=self.site['base']+'other.html'),
                            dict(revision=1), dict(revision=True), dict(property='sc-domain:other.example')]:
                with self.assertRaises(ValueError):
                    indexing.run(self.store, dict(self.raw, **options))
            call.assert_not_called()
            def change(*args, **kwargs):
                self.store.save(self.site['id'], dict(self.site, title='New revision'), self.site['revision'])
                return dict(inspectionResult=dict(indexStatusResult=dict(verdict='PASS')))
            call.side_effect = change
            with self.assertRaises(Conflict):
                indexing.run(self.store, self.raw)
        with self.store.connect() as db:
            self.assertEqual(indexing.history(db, self.site['id']), [])

    def test_old_manual_request_and_two_rounds_across_31_pages(self):
        from pages import prepare_page
        raw = {key: value for key, value in self.raw.items() if key not in ('page', 'revision')}
        with patch('indexing.request', return_value=dict(inspectionResult=dict(indexStatusResult=dict(verdict='PASS')))):
            indexing.run(self.store, raw)
        from presets import block, project
        draft = project('Lake', '', '#112233', '#223344', [block('hero', 'Lake')])
        draft['base'] = 'https://lake.example/'
        for number in range(30):
            prepare_page(draft, dict(action='create', name=f'Map {number}', slug=f'map-{number}'))
        site = self.store.create(draft)
        self.raw.update(id=site['id'], revision=site['revision'])
        with self.store.connect() as db:
            for verdict in ('PASS', 'FAIL'):
                for row in indexing.pages(site):
                    indexing.save(db, site['id'], dict(created=indexing.datetime.now(indexing.UTC).isoformat(),
                        property=self.raw['property'], url=row['url'], report=dict(verdict=verdict)))
            self.assertEqual(len(indexing.history(db, site['id'])), 50)
        result = indexing.monitor(self.store, self.raw)['pages']
        self.assertEqual(len(result), 31)
        self.assertTrue(all(row['issues'][0]['state'] == 'new' for row in result))

    def test_noindex_excluded_and_evidence_survives_profile_transfer(self):
        from analytics import ProviderError
        from pathlib import Path
        from profile_archive import write_archive, restore_archive
        self.check(verdict='PASS')
        with patch('indexing.request', side_effect=ProviderError('unavailable', 'temporary')), self.assertRaises(ValueError):
            indexing.run(self.store, self.raw)
        changed = self.store.save(self.site['id'], dict(self.site, noindex=True), self.site['revision'])
        self.raw.update(revision=changed['revision'])
        result = self.monitor()
        self.assertFalse(result['eligible'])
        self.assertEqual(result['verdict'], 'PASS')
        self.assertIsNotNone(result['failure'])
        with patch('indexing.request') as request, self.assertRaises(ValueError):
            indexing.run(self.store, self.raw)
        request.assert_not_called()
        target = Path(self.enterContext(TemporaryDirectory()))
        archive = target / 'profile.zip'
        write_archive(self.store.root, archive)
        with make_server(restore_archive(target, archive)) as copy:
            self.assertEqual(indexing.monitor(copy.store, self.raw)['pages'][0], result)
