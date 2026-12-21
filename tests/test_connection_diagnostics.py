from socket import gaierror
from ssl import SSLCertVerificationError
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import make_server
import connection_diagnostics as diagnostics
import site_dashboard


class ConnectionDiagnosticsTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.server = self.enterContext(make_server(root))
        self.store = self.server.store
        self.studio, self.other, *_ = self.store.list()

    def test_scoped_mcp_process_handshake_reports_protocol_and_selection(self):
        result = diagnostics.run(self.store, self.studio['id'], {'targets': ['mcp']})['checks'][0]
        self.assertEqual((result['target'], result['state']), ('mcp', 'connected'))
        self.assertEqual(result['scope'], 'selected-projects')
        self.assertRegex(result['protocol'], r'^\d{4}-\d{2}-\d{2}$')
        self.assertNotIn(str(self.store.root), str(result))

    def test_https_distinguishes_auth_and_tls_without_requesting_credentials(self):
        def restriction(url, accepted, size, **options):
            self.assertEqual(url, 'https://api.github.com/meta')
            self.assertIsNone(accepted)
            self.assertTrue(options['same_origin'])
            options['observation']['status'] = 403
            return b'', url, 'utf-8'

        with patch('connection_diagnostics.fetch_resource', side_effect=restriction):
            report = diagnostics.probe_https('github')
        self.assertEqual((report['state'], report['http']), ('restricted', 403))
        for error, state in [(SSLCertVerificationError('certificate'), 'tls_error'),
                             (gaierror('dns'), 'dns_error'), (TimeoutError(), 'timeout')]:
            with self.subTest(state=state):
                def offline(*args, **kwargs):
                    raise ValueError('Private diagnostic details') from error

                with patch('connection_diagnostics.fetch_resource', side_effect=offline):
                    report = diagnostics.probe_https('github')
                self.assertEqual((report['state'], report['http']), (state, None))
                self.assertNotIn('Private', str(report))

    def test_report_history_and_dashboard_are_project_scoped_and_latest_per_target(self):
        def sample(target):
            return dict(target=target, state='reachable', milliseconds=15, http=200)

        with patch('connection_diagnostics.probe_https', side_effect=sample) as probe:
            diagnostics.run(self.store, self.studio['id'], {'targets': ['github', 'cloudflare', 'github']})
            diagnostics.run(self.store, self.other['id'], {'targets': ['vercel']})
            diagnostics.run(self.store, self.studio['id'], {'targets': ['github']})
            with self.assertRaises(ValueError):
                diagnostics.run(self.store, self.studio['id'], {'targets': ['http://localhost/']})
        self.assertEqual(probe.call_count, 4)
        with self.store.connect() as db:
            self.assertEqual(len(diagnostics.history(db, self.studio['id'])), 2)
            report = site_dashboard.report(db, self.store.assets, {'project': self.studio['id']})
        self.assertEqual([check['target'] for check in report['connection_checks']], ['github', 'cloudflare'])
