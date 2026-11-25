from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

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
