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
