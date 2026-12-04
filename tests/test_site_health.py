from datetime import UTC, datetime, timedelta
from email.message import Message
from ssl import CERT_REQUIRED, SSLCertVerificationError
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from app import make_server
import site_health

class SiteHealthTests(TestCase):
    def test_reads_headers_robots_sitemap_and_saves_history(self):
        def resource(url, types, limit, time_limit=20, observation=None):
            observation.update(status=200, headers_ms=35, robots='noindex', expires='Jan 10 12:00:00 2030 GMT')
            if url.endswith('/robots.txt'):
                return b'User-agent: Googlebot\nDisallow: /guide\nSitemap: https://example.org/map.xml', url, 'utf-8'
            if url.endswith('/map.xml'):
                return b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"/>', url, 'utf-8'
            return b'<title>Guide</title><link rel="canonical" href="/other"><h1>Guide</h1>', url, 'utf-8'
        with patch('site_health.fetch_resource', side_effect=resource):
            report = site_health.capture('https://example.org/guide')
        self.assertEqual((report['http'], report['headers_ms'], report['robots'], report['sitemap']), (200, 35, 'blocked', 'present'))
        self.assertTrue(any('noindex' in finding for finding in report['findings']))
        self.assertTrue(any('Canonical' in finding for finding in report['findings']))
        temp = self.enterContext(TemporaryDirectory())
        with make_server(temp) as server, server.store.connect() as db:
            saved = site_health.save(db, 'project', report)
            self.assertEqual(site_health.history(db, 'project'), [saved])
            self.assertEqual(site_health.history(db, 'other'), [])

    def test_preserves_status_if_page_is_missing(self):
        def failure(url, types, limit, time_limit, observation):
            observation.update(status=404, headers_ms=20)
            raise ValueError('HTTP 404')
        with patch('site_health.fetch_resource', side_effect=failure) as client:
            result = site_health.capture('https://example.org/missing')
        self.assertEqual(result['http'], 404)
        self.assertEqual(client.call_count, 1)
        with self.assertRaises(ValueError):
            site_health.capture('file:///etc/hosts')

    def test_sitemap_rejects_entity_declarations(self):
        payload = '<!DOCTYPE urlset [<!ENTITY x "value">]><urlset>&x;</urlset>'.encode('utf-16')
        with patch('site_health.fetch_resource', return_value=(payload, 'https://example.org/sitemap.xml', 'utf-16')):
            self.assertEqual(site_health.sitemap_check('https://example.org', ''), 'unknown')

    def test_collects_expiration_before_following_redirect_that_fails_hostname_verification(self):
        first = Mock()
        first.sock.getpeercert.return_value = {'notAfter': 'Jan 10 12:00:00 2030 GMT'}
        first.getresponse.return_value = Mock(status=302, headers=Message(),
                                             getheader=Mock(return_value='https://other.example.org/'))
        bad_host = SSLCertVerificationError('certificate name does not match')
        bad_host.verify_code = 62
        second = Mock()
        second.connect.side_effect = bad_host
        with (patch('importer.HTTPSConnection', side_effect=[first, second]) as https,
              patch('importer.resolve_public', return_value='1.1.1.1')):
            report = site_health.capture('https://example.org/guide')
        self.assertEqual(report['url'], 'https://other.example.org/')
        self.assertIsNone(report['http'])
        self.assertTrue(report['tls_failed'])
        self.assertEqual(report['tls'], [
            dict(host='example.org', state='valid', matches_host=True, expires='2030-01-10T12:00:00+00:00'),
            dict(host='other.example.org', state='hostname_mismatch', matches_host=False, expires=None),
        ])
        self.assertEqual([call.args[0] for call in https.call_args_list], ['example.org', 'other.example.org'])
        for request in https.call_args_list:
            self.assertTrue(request.kwargs['context'].check_hostname)
            self.assertEqual(request.kwargs['context'].verify_mode, CERT_REQUIRED)
        second.request.assert_not_called()

    def test_notifications_use_latest_known_results_and_clear_after_renewal_or_https_redirect(self):
        clock = datetime(2030, 1, 1, tzinfo=UTC)
        expiring = dict(host='example.org', state='valid', matches_host=True,
                        expires=(clock + timedelta(days=30)).isoformat())
        renewed = dict(expiring, expires=(clock + timedelta(days=90)).isoformat())
        plain = dict(host='example.org', state='http', matches_host=None, expires=None)
        address = 'http://example.org/'
        with make_server(self.enterContext(TemporaryDirectory())) as server:
            project = server.store.list()[0]['id']
            with server.store.connect() as db:
                site_health.save(db, project, dict(requested=address, tls=[plain]))
                self.assertEqual([item['state'] for item in site_health.certificate_notifications(db, clock)], ['http'])
                site_health.save(db, project, dict(requested=address, tls=[expiring]))
                site_health.save(db, project, dict(requested=address, tls=[]))
                self.assertEqual([item['state'] for item in site_health.certificate_notifications(db, clock)], ['expiring'])
                self.assertEqual([item['state'] for item in site_health.certificate_notifications(
                    db, clock + timedelta(days=31))], ['elapsed'])
                site_health.save(db, project, dict(requested=address, tls=[renewed]))
                self.assertEqual(site_health.certificate_notifications(db, clock), [])
