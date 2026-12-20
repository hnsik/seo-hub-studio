import csv
from io import StringIO
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import make_server
from block_catalog import LINK_LIST_TYPES
import index_diagnostics as diagnostics
import indexing
import internal_links
from pages import change_page
from presets import block, project
from render import render, site_files
import site_health
from storage import Conflict


class DiagnosticsTests(TestCase):
    def setUp(self):
        self.store = self.enterContext(make_server(self.enterContext(TemporaryDirectory()))).store
        text = 'One two three four five six seven eight nine ten eleven twelve thirteen fourteen'
        data = project('Lake Route', '', '#112233', '#224466',
                       [block('hero', 'Lake route', text), block('footer', 'Contact')])
        self.base = 'https://walk.example/'
        data['base'] = self.base
        first = self.store.create(data)
        self.site = change_page(self.store, dict(id=first['id'], revision=1, action='duplicate',
                                                 name='Lake map', slug='map'))

    def test_suggestions_skip_all_eight_existing_link_lists_and_noindex(self):
        for kind in LINK_LIST_TYPES:
            existing = block(kind, 'Map', 'See map|map.html')
            data = dict(self.site, blocks=[*self.site['blocks'], existing])
            with self.subTest(kind=kind):
                self.assertIn('href="map.html"', render(data, self.store.assets)[0])
                self.assertFalse(internal_links.suggestions(data, ''))
        link = block('hero', 'Map', button='Open', url=self.base + 'map.html?ref=guide#details')
        self.assertFalse(internal_links.suggestions(dict(self.site, blocks=[link]), ''))
        link['url'] = 'https://another.example/map.html'
        self.assertTrue(internal_links.suggestions(dict(self.site, blocks=[link]), ''))
        self.site['pages'][0]['noindex'] = True
        self.assertFalse(internal_links.suggestions(self.site, ''))
        self.site['pages'][0].update(slug='404', noindex=False)
        self.assertFalse(internal_links.suggestions(self.site, ''))

    def test_link_fix_and_rollback_change_reachability_without_editing_other_pages(self):
        first, second = diagnostics.report(self.store, self.site)['pages']
        self.assertTrue(first['reachable'])
        self.assertFalse(second['reachable'])
        self.assertEqual({c['code'] for c in second['checks']}, {'duplicate', 'unreachable', 'unknown_http', 'unknown_index'})
        self.assertTrue(all(c['kind'] == 'risk' for c in second['checks'] if not c['code'].startswith('unknown_')))
        updated = internal_links.apply(self.store, dict(id=self.site['id'], revision=self.site['revision'],
                                                        targets=['map'], page=''))
        self.assertEqual([b['kind'] for b in updated['blocks']][-2:], ['links', 'footer'])
        self.assertEqual(updated['pages'], self.site['pages'])
        with self.assertRaises(Conflict):
            diagnostics.report(self.store, self.site)
        row = diagnostics.report(self.store, updated)['pages'][1]
        self.assertTrue(row['reachable'])
        self.assertEqual(row['incoming'], ['index.html'])
        self.assertEqual(row['contextual'], ['index.html'])
        reverted = self.store.restore(updated['id'], self.site['revision'], updated['revision'])
        self.assertFalse(diagnostics.report(self.store, reverted)['pages'][1]['reachable'])

    def test_export_problems_cover_html_robots_map_and_script(self):
        files = site_files(self.site, self.store.assets)
        files['robots.txt'] = b'User-agent: *\nDisallow: /map.html\n'
        files['sitemap.xml'] = b'<invalid>'
        files['map.html'] = files['map.html'].replace(b'rel="canonical"', b'rel="other"').replace(
            b'</head>', b'<meta name="robots" content="noindex"><script src="broken.js"></script>'
                         b'<script src="missing.js"></script></head>')
        files['broken.js'] = b'const x = ;'
        data = diagnostics.analyze(self.site, files)
        codes = [c['code'] for c in data['pages'][1]['checks'] if c['kind'] == 'fact']
        self.assertCountEqual(codes, ['robots', 'sitemap', 'canonical', 'noindex', 'script', 'script'])
        self.assertNotIn('robots', [c['code'] for c in data['pages'][0]['checks']])

    def test_offline_reports_are_scoped_to_the_exact_url_and_project(self):
        address = self.base + 'map.html'
        health = dict(requested=address, url=address, http=503, findings=[], sitemap='missing', robots='blocked')
        google = dict(url=address, created='2026-01-01T00:00:00+00:00',
                      report=dict(coverageState='=formula', pageFetchState='SERVER_ERROR',
                                  indexingState='BLOCKED_BY_META_TAG', googleCanonical=self.base))
        with self.store.connect() as db:
            site_health.save(db, self.site['id'], health)
            site_health.save(db, self.site['id'], dict(health, requested=address + '?ref=other', http=401))
            site_health.save(db, 'other', dict(health, http=404))
            indexing.save(db, self.site['id'], google)
        with patch('site_health.fetch_resource') as network, patch('indexing.request') as inspection:
            report = diagnostics.report(self.store, self.site)
            network.assert_not_called()
            inspection.assert_not_called()
        first, second = report['pages']
        self.assertIn('unknown_index', {c['code'] for c in first['checks']})
        facts = {c['code']: c for c in second['checks'] if c['kind'] == 'fact'}
        self.assertEqual(facts['http']['message'], 'HTTP 503.')
        self.assertEqual(facts['indexingState']['date'], google['created'])
        self.assertEqual(facts['googleCanonical']['source'], 'Search Console')
        self.assertIn('remote_robots', facts)
        self.assertIn('remote_map', facts)
        records = list(csv.DictReader(StringIO(diagnostics.export_csv(report).decode('utf-8-sig'))))
        self.assertEqual(next(r['Наблюдение'] for r in records if r['Код'] == 'google_status'), "'=formula")
        self.assertEqual(self.store.get(self.site['id']), self.site)

    def test_no_public_base_and_deliberate_exclusion_are_distinct(self):
        self.site['base'] = ''
        self.site['pages'][0]['noindex'] = True
        data = diagnostics.analyze(self.site, site_files(self.site, self.store.assets))
        first, excluded = data['pages']
        self.assertTrue(first['noindex'])
        self.assertEqual([c['code'] for c in first['checks']], ['base'])
        self.assertEqual([c['code'] for c in excluded['checks']], ['excluded'])
        self.assertEqual(excluded['checks'][0]['kind'], 'info')

    def test_manual_links_require_explicit_choice_and_keep_exclusions(self):
        data = self.site
        data['pages'][0].update(title='Island', description='', blocks=[block('hero', 'Island')])
        data = self.store.save(data['id'], data, data['revision'])
        request = dict(id=data['id'], revision=data['revision'], targets=['map'])
        self.assertFalse(internal_links.suggestions(data, ''))
        for raw in (request, dict(request, manual='true')):
            with self.assertRaises(ValueError):
                internal_links.apply(self.store, raw)
        for changes in (dict(lang='fr'), dict(noindex=True), dict(slug='404')):
            other = dict(data, pages=[dict(data['pages'][0], **changes)])
            self.assertFalse(internal_links.suggestions(other, '', manual=True))
        updated = internal_links.apply(self.store, dict(request, manual=True))
        self.assertFalse(internal_links.suggestions(updated, '', manual=True))
        self.assertTrue(diagnostics.report(self.store, updated)['pages'][1]['reachable'])

    def test_disconnected_cycle_and_auto_header_are_distinguished(self):
        data = change_page(self.store, dict(id=self.site['id'], revision=self.site['revision'],
                                            action='create', slug='lake', name='Lake trail'))
        first, second = data['pages']
        first['blocks'] = [block('links', 'Lake', 'Lake|lake.html')]
        second['blocks'] = [block('links', 'Route', 'Map|map.html')]
        rows = diagnostics.analyze(data, site_files(data, self.store.assets))['pages']
        self.assertEqual(rows[1]['incoming'], ['lake.html'])
        self.assertFalse(rows[1]['reachable'] or rows[2]['reachable'])
        data['blocks'].insert(0, block('header', 'Auto navigation'))
        rows = diagnostics.analyze(data, site_files(data, self.store.assets))['pages']
        self.assertTrue(all(r['reachable'] for r in rows))
        self.assertIn('index.html', rows[1]['incoming'])
        self.assertEqual(rows[1]['contextual'], ['lake.html'])

    def test_deployment_prefix_and_latest_exact_remote_observation(self):
        base = 'https://example.github.io/guide/'
        self.assertEqual(internal_links.local_page(base, base + 'map.html?p=1'), 'map.html')
        self.assertEqual(internal_links.local_page(base, 'https://example.github.io/other/map.html'), '')
        self.assertEqual(internal_links.local_page(base, 'https://example.github.io/guide2/map.html'), '')
        self.assertEqual(internal_links.local_page(base, '#map'), '')
        self.assertEqual(internal_links.local_page(base, '/guide/map.html'), 'map.html')
        self.assertEqual(internal_links.local_page(base, '/map.html'), '')
        self.assertEqual(internal_links.local_page(base, '../map.html'), '')
        self.assertEqual(internal_links.local_page('', './map.html?ref=guide'), 'map.html')
        self.assertEqual(internal_links.local_page('', 'https://local.invalid/map.html'), '')
        item = dict(requested=self.base, url=self.base, http=403, findings=[], created='2026-11-01')
        good = dict(item, http=200, created='2026-11-02')
        data = diagnostics.analyze(self.site, site_files(self.site, self.store.assets), [good, item])
        row = data['pages'][0]
        self.assertIn('http_ok', {r['code'] for r in row['checks']})
        self.assertNotIn('http', {r['code'] for r in row['checks']})
        self.assertNotIn('403', str(row))
