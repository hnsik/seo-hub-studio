import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from app import make_server
import index_diagnostics
from pages import change_page
import performance_audit as audit
from profile_archive import write_archive, restore_archive
from storage import Conflict


def record(url='https://walk.example/', device='PHONE'):
    return dict(key=dict(url=url, formFactor=device),
                metrics=dict(largest_contentful_paint=dict(percentiles=dict(p75=2300)),
                             interaction_to_next_paint=dict(percentiles=dict(p75=295)),
                             cumulative_layout_shift=dict(percentiles=dict(p75='0.08'))),
                collectionPeriod=dict(firstDate=dict(year=2025, month=7, day=1),
                                      lastDate=dict(year=2025, month=7, day=28)))


class PerformanceTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = self.enterContext(make_server(self.root / 'initial')).store
        first = self.store.get(self.store.list()[0]['id'])
        self.site = self.store.save(first['id'], dict(first, base='https://walk.example/'), first['revision'])
        self.ctx = dict(id=self.site['id'], revision=self.site['revision'])

    def run_action(self, action, **options):
        return audit.run(self.store, dict(self.ctx, action=action, **options))

    def test_crux_preserves_missing_values_and_device_scope(self):
        item = record(device='ALL_FORM_FACTORS')
        item['key']['effectiveConnectionType'] = '4G'
        del item['metrics']['interaction_to_next_paint']
        result = audit.crux(json.dumps(dict(record=item, private='never-stored')), self.site['base'])
        self.assertEqual(result['connection'], '4G')
        self.assertIsNone(result['inp'])
        self.assertEqual((result['lcp'], result['cls']), (2300, .08))
        self.assertNotIn('never-stored', str(result))
        del item['key']['formFactor']
        self.assertEqual(audit.crux(json.dumps(dict(record=item)), self.site['base'])['device'], 'ALL_FORM_FACTORS')

    def test_crux_rejects_wrong_address_scope_date_or_value(self):
        wrong = [record('https://walk.example/other.html'), record(device='watch'),
                 dict(record(), key=dict(origin=self.site['base'])), dict(record(), collectionPeriod={}),
                 dict(record(), metrics={})]
        for bad in [None, -1, True, '0,1', 'NaN', float('inf'), 10**400]:
            item = record()
            item['metrics']['cumulative_layout_shift']['percentiles']['p75'] = bad
            wrong.append(item)
        for content in [json.dumps(dict(record=item)) for item in wrong] + ['null', '["bad"]', 'a'*524289]:
            with self.assertRaises(ValueError):
                self.run_action('crux', content=content)
        self.assertEqual(self.run_action('history')['history'], [])

    def test_profile_round_trip_and_deletion_require_exact_project_and_page(self):
        site = change_page(self.store, dict(self.ctx, action='create', name='Map', slug='map'))
        self.ctx.update(revision=site['revision'])
        data = self.run_action('crux', page='map', content=json.dumps(dict(record=record(site['base']+'map.html'))))
        self.assertEqual(self.run_action('history')['history'], [])
        ident = data['history'][0]['id']
        for args in (dict(confirmed=True), dict(page='map', confirmed=1), dict(confirmed=True, page='map', id='other')):
            with self.assertRaises((ValueError, KeyError)):
                self.run_action('delete', sample=ident, **args)
        path = self.root / 'copy.zip'
        write_archive(self.store.root, path)
        with make_server(restore_archive(self.root, path)) as copy:
            self.assertEqual(audit.run(copy.store, dict(self.ctx, page='map', action='history')), data)
        self.assertEqual(self.run_action('delete', page='map', sample=ident, confirmed=True)['history'], [])
        self.assertEqual(self.store.get(site['id']), site)

    def test_lab_race_does_not_attribute_results_to_the_next_edit(self):
        def edit(*args):
            self.store.save(self.site['id'], dict(self.site, title='Changed'), self.site['revision'])
            return dict(source='lab')
        with patch.object(audit, 'measure', side_effect=edit):
            with self.assertRaises(Conflict):
                self.run_action('lab', width=390)
        self.ctx['revision'] += 1
        self.assertFalse(self.run_action('history')['history'])

    def test_limit_keeps_newest_and_invalid_width_or_missing_browser_do_not_write(self):
        for i in range(32):
            item = record()
            item['metrics']['largest_contentful_paint']['percentiles']['p75'] = i
            self.run_action('crux', content=json.dumps(dict(record=item)))
        with patch.object(audit.capture, 'browser_program', return_value=''):
            for width in [True, 200, 390, [], 390.0]:
                with self.assertRaises(ValueError):
                    self.run_action('lab', width=width)
        self.assertEqual([row['lcp'] for row in self.run_action('history')['history']], list(range(31, 1, -1)))

    def test_runtime_errors_only_apply_to_the_latest_lab_of_this_width_and_revision(self):
        def sample(files, name, width):
            return dict(source='lab', width=width, exceptions=1, rejections=2, brokenScripts=0)
        with patch.object(audit, 'measure', side_effect=sample):
            for width in (390, 1366, 390):
                self.run_action('lab', width=width)

        def errors(ctx):
            report = index_diagnostics.report(self.store, ctx)
            return [item for item in report['pages'][0]['checks'] if item['code'] == 'runtime']
        self.assertEqual(len(errors(self.ctx)), 2)
        good = dict(source='lab', width=390, exceptions=0, rejections=0, brokenScripts=0)
        with patch.object(audit, 'measure', return_value=good):
            self.run_action('lab', width=390)
        self.assertEqual(len(errors(self.ctx)), 1)
        self.assertIn('1366', errors(self.ctx)[0]['message'])
        changed = self.store.save(self.site['id'], dict(self.site, title='Changed'), self.site['revision'])
        self.assertEqual(errors(changed), [])

    def test_offline_page_limits_only_allow_listed_scripts_and_local_assets(self):
        files = {'index.html': (b'<!doctype html><html lang="ru"><head><link href="site.css">'
                                b'<script defer src="site-order.js"></script><script src="unknown.js"></script>'
                                b'<style>i{background:url("assets/i.png")}</style></head>'
                                b'<body>site.css <img src="assets/i.png"><img src="assets/absent.png"></body>'),
                 'site.css': b'body{}', 'assets/i.png': b'image', 'site-order.js': b'approved',
                 'unknown.js': b'bad', 'assets/unused.jpg': b'x' * 500}
        with patch.object(audit.capture, 'MAX_RESOURCE', 420):
            html = audit.offline_page(files, 'index.html')
        self.assertTrue(html.startswith('<!doctype html><html lang="ru"><head><meta http-equiv="Content-Security-Policy"'))
        self.assertEqual(html.count('data:image/png;base64,'), 2)
        self.assertIn('href="data:text/css;base64,', html)
        self.assertIn('<body>site.css ', html)
        self.assertIn('src="assets/absent.png"', html)
        self.assertIn('<script src="unknown.js">', html)
        self.assertIn('defer src="data:application/javascript;base64,', html)
        self.assertEqual(html.count('<script nonce='), 1)
        self.assertNotEqual(html, audit.offline_page(files, 'index.html'))
        for limit, size in [('MAX_RESOURCE', 8), ('TOTAL_RESOURCES', len(files['index.html']) + 2)]:
            with patch.object(audit.capture, limit, size), self.assertRaises(ValueError):
                audit.offline_page(files, 'index.html')

    def test_document_transport_preserves_unicode_chunks_and_requires_blob(self):
        browser = audit.capture.BrowserSession(Mock())
        html = 'я' * 65535 + '🌍' + 'финиш'
        for url in ('blob:null/fixture', 'https://external.example/', None):
            with patch.object(browser, 'call', side_effect=[
                dict(result=dict(objectId='parts')), {}, {}, dict(result=dict(value=url))
            ]) as call:
                if url == 'blob:null/fixture':
                    self.assertEqual(audit.document_url(browser, html), url)
                else:
                    with self.assertRaises(ValueError):
                        audit.document_url(browser, html)
                chunks = [args.kwargs['arguments'][0]['value'] for args in call.call_args_list[1:-1]]
                self.assertEqual(''.join(chunks), html)
                self.assertTrue(all(len(chunk) <= 65536 for chunk in chunks))
