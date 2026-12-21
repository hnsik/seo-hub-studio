import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import make_server
import link_checks
from pages import change_page
import performance_audit
from presets import block, project
import seo_report
from storage import Conflict
from test_performance_audit import record


class TechnicalReportTests(TestCase):
    def setUp(self):
        self.store = self.enterContext(make_server(self.enterContext(TemporaryDirectory()))).store
        data = project('Lakes', '', '#101827', '#ffffff', [
            block('hero', 'Summer lake'), block('links', 'Links', 'Other|https://lake.example/a?foo=private#secret')])
        self.site = self.store.create(dict(data, base='https://walk.example/'))
        self.context = dict(id=self.site['id'], revision=self.site['revision'])

    def test_heading_order_nested_text_and_label_evidence(self):
        page = seo_report.Structure(b'<h1><em>Test</em></h1><h3></h3><img alt=""><img><input>')
        self.assertEqual(page.heading_issues(), ['Пустой H3', 'Пропуск уровня перед H3'])
        self.assertEqual(page.missing_alt, 1)
        self.assertEqual(page.unlabelled, 1)

    def test_language_sets_and_exclusions_compare_real_alternate_tags(self):
        other = 'fr' if self.site['lang'] != 'fr' else 'en'
        updated = change_page(self.store, dict(self.context, action='localize', slug='guide', name='Guide', language=other))
        report = seo_report.build(self.store, updated)
        self.assertEqual([r['level'] for r in report['rows'] if r['title'] == 'Hreflang'], ['pass', 'pass'])
        files = seo_report.site_files(updated, self.store.assets)
        files['index.html'] = files['index.html'].replace(b'hreflang="x-default"', b'hreflang="fr"')
        with patch.object(seo_report, 'site_files', return_value=files):
            rows = seo_report.build(self.store, updated)['rows']
            self.assertEqual([r['page'] for r in rows if r['title'] == 'Hreflang' and r['level'] == 'warning'],
                             ['index.html'])
        updated['pages'][0]['noindex'] = True
        saved = self.store.save(updated['id'], updated, updated['revision'])
        self.assertFalse([r for r in seo_report.build(self.store, saved)['rows'] if r['title'] == 'Hreflang'])

    def test_saved_chain_hidden_query_no_network_and_no_revision_change(self):
        with patch('link_checks.public_status', return_value=dict(status='redirected', chain=[301, 302, 200])):
            link_checks.run(self.store, dict(projects=[self.context], external=True))
        with patch('link_checks.public_status') as check, patch('site_health.fetch_resource') as network:
            report = seo_report.build(self.store, self.context)
            network.assert_not_called()
            check.assert_not_called()
        rows = report['rows']
        redirect, = [r for r in rows if r['title'] == 'Перенаправление']
        self.assertEqual(redirect['message'], 'https://lake.example/a · 301 → 302 → 200')
        self.assertTrue(redirect['checked'])
        self.assertNotIn('private', str(rows))
        self.assertEqual(self.store.get(self.site['id']), self.site)
        self.assertEqual(sum(report['counts'].values()), len(rows))
        saved = self.store.save(self.site['id'], dict(self.site, title='New'), self.site['revision'])
        with self.assertRaises(Conflict):
            seo_report.build(self.store, self.context)
        self.assertNotIn('301 →', str(seo_report.build(self.store, saved)))

    def test_lab_scope_and_crux_period_do_not_mix_across_versions_or_domains(self):
        ctx = self.context
        with patch.object(performance_audit, 'measure', return_value=dict(
                source='lab', width=390, lcp=7000, cls=.25, overflow=16, exceptions=0, rejections=0, brokenScripts=0)):
            performance_audit.run(self.store, dict(ctx, action='lab', width=390))
        field = record()
        for month in (7, 5):
            field['collectionPeriod']['lastDate']['month'] = month
            field['collectionPeriod']['firstDate']['month'] = month
            field['metrics']['interaction_to_next_paint']['percentiles']['p75'] = month * 100
            performance_audit.run(self.store, dict(ctx, action='crux', content=json.dumps(dict(record=field))))
        rows = seo_report.build(self.store, ctx)['rows']
        self.assertTrue(any(r['source'].startswith('Лаборатория') for r in rows))
        self.assertIn('700 мс', str(rows))
        self.assertNotIn('500 мс', str(rows))
        saved = self.store.save(ctx['id'], dict(self.site, title='New'), ctx['revision'])
        changed = seo_report.build(self.store, saved)['rows']
        self.assertFalse(any(r['source'].startswith('Лаборатория') for r in changed))
        self.assertIn('700 мс', str(changed))
        saved = self.store.save(ctx['id'], dict(saved, base='https://another.example/'), saved['revision'])
        self.assertNotIn('700 мс', str(seo_report.build(self.store, saved)))

    def test_missing_file_and_count_of_unused_profile_files(self):
        asset = 'a'*64 + '.png'
        (self.store.assets / asset).write_bytes(b'file not referenced in any project')
        self.site['blocks'][0]['image'] = 'b'*64 + '.png'
        site = self.store.save(self.site['id'], self.site, self.context['revision'])
        result = seo_report.build(self.store, site)
        self.assertGreater(result['counts']['error'], 0)
        self.assertIn('Вне сохранённых проектов · 1.', str(result))
        self.assertNotIn(asset, str(result))
