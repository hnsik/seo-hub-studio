import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import domain_archive
import backlinks
from app import make_server

NAME = 'example.org'
ORIGINAL = 'https://example.org/'
STAMP = '20190103040506'
HTML = b'''<title>Historical Gardening</title><h1>Gardening guide</h1><p>Gardening notes.</p>
    <link rel="canonical" href="https://other.example/">
    <a href="/tools">Internal</a><a href="https://seed.example/tools">Seeds</a>
    <script>document.write('<a href="https://script.example/">Script link</a>')</script>'''


def wayback(url, types, limit, **options):
    if url.startswith(domain_archive.CDX):
        index = [['timestamp', 'original'], [STAMP, ORIGINAL]]
        return json.dumps(index).encode(), url, 'utf-8'
    if url == domain_archive.replay(STAMP, ORIGINAL, raw=True):
        return HTML, url, 'utf-8'
    raise AssertionError(url)


class DomainArchiveTests(TestCase):
    def test_cdx_bounds_history_to_exact_public_home_and_one_capture_per_year(self):
        rows = [['timestamp', 'original'], [STAMP, ORIGINAL], ['20191201000000', ORIGINAL],
                ['20200102000000', 'http://example.org/'], ['20210102000000', 'https://other.example/'],
                ['20220102000000', ORIGINAL + 'deep'], ['20232202000000', ORIGINAL]]
        with patch('domain_archive.fetch_resource', return_value=(json.dumps(rows).encode(), '', 'utf-8')) as network:
            history = domain_archive.history('EXAMPLE.ORG.')
        self.assertEqual(history['status'], 'found')
        self.assertEqual([item['timestamp'] for item in history['captures']], ['20200102000000', STAMP])
        resource = urlsplit(network.call_args.args[0])
        self.assertEqual(resource.netloc, 'web.archive.org')
        self.assertEqual(parse_qs(resource.query)['url'], ['example.org/'])
        self.assertEqual(parse_qs(resource.query)['collapse'], ['timestamp:4'])
        self.assertTrue(network.call_args.kwargs['same_origin'])

    def test_archive_can_read_topic_and_outbound_evidence_without_loading_page_scripts(self):
        with patch('domain_archive.fetch_resource', side_effect=wayback) as network:
            analyzed = domain_archive.analyze(dict(name=NAME, timestamp=STAMP, original=ORIGINAL))
        network.assert_called_once()
        self.assertEqual(analyzed['status'], 'found')
        self.assertEqual(analyzed['title'], 'Historical Gardening')
        self.assertEqual(analyzed['headings'], [{'level': 'h1', 'text': 'Gardening guide'}])
        self.assertEqual(analyzed['link_hosts'], [dict(host='seed.example', count=1)])
        self.assertEqual(analyzed['outbound'], 1)
        self.assertIn('Canonical указывает на другой домен.', analyzed['observations'])
        with patch('domain_archive.fetch_resource') as network:
            for bad in ('http://127.0.0.1/', 'https://example.org/private', 'https://example.org:8443/',
                        'https://other.example/'):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    domain_archive.analyze(dict(name=NAME, timestamp=STAMP, original=bad))
            network.assert_not_called()

    def test_archive_distinguishes_no_capture_from_bad_or_unavailable_response(self):
        with patch('domain_archive.fetch_resource', return_value=(b'[]', '', 'utf-8')):
            self.assertEqual(domain_archive.history(NAME)['status'], 'empty')
        with patch('domain_archive.fetch_resource', return_value=(b'[["unexpected"]]', '', 'utf-8')):
            self.assertEqual(domain_archive.history(NAME)['status'], 'unavailable')
        with patch('domain_archive.fetch_resource', return_value=(HTML, 'https://web.archive.org/', 'utf-8')):
            result = domain_archive.analyze(dict(name=NAME, timestamp=STAMP, original=ORIGINAL))
        self.assertEqual(result['status'], 'unavailable')

    def test_backlink_evidence_uses_latest_reports_scoped_to_project_and_name(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as server, server.store.connect() as db:
            first, second, *_ = server.store.list()
            reports = [
                (first, '2025-01-01', ['https://older.example/,https://example.org/']),
                (first, '2025-02-01', ['https://kept.example/,https://www.example.org/blog',
                                      'https://ignored.example/,https://example.org.evil.example/']),
                (second, '2025-03-01', ['https://foreign.example/,https://example.org/']),
            ]
            for project, day, pairs in reports:
                params = dict(provider='Fixture', scope='Links', day=day)
                body = ('source_url,target_url\n' + '\n'.join(pairs) + '\n').encode()
                backlinks.import_report(db, project['id'], params, body)
            evidence = domain_archive.backlink_evidence(db, first['id'], 'www.example.org')
            self.assertEqual(evidence, dict(count=1, sources=[
                dict(provider='Fixture', scope='Links', day='2025-02-01', count=1)]))
            self.assertEqual(domain_archive.backlink_evidence(db, first['id'], 'unrelated.example')['count'], 0)
