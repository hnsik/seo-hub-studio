from base64 import b64encode
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image
from app import make_server
import competitor_paths
import competitor_evidence
import competitor_studies as studies
import competitors
import reference_analysis
import reference_layout
import site_screenshots

URL = 'https://example.vercel.app/guide'
HTML = '<html lang="en"><header>Site</header><nav><a href="/map">Map</a></nav><h1>Guide</h1><h2>Map</h2><p>City</p><footer>Footer</footer></html>'


def png():
    data = BytesIO()
    Image.new('RGB', (390, 844), 'red').save(data, format='PNG')
    return b64encode(data.getvalue()).decode()


class LayoutTests(TestCase):
    def setUp(self):
        self.program = self.enterContext(patch('site_screenshots.browser_program', return_value='browser'))
        self.browser = Mock()
        self.browser.photograph_embedded.return_value = png()
        self.browser.call.return_value = {'result': {'value': {'viewport': 390}}}
        self.session = self.enterContext(patch('site_screenshots.snapshot_session', return_value=nullcontext(self.browser)))

    def test_retry_without_reloading_html_or_css(self):
        self.session.side_effect = [TimeoutError('private path'), nullcontext(self.browser)]
        html = HTML + '<link rel="stylesheet" href="/body.css"><link rel="stylesheet" href="https://outside.example/b.css">'
        with patch('importer.fetch_resource', return_value=(b'h1{color:red}', URL, 'utf-8')) as request:
            info, image = reference_layout.capture_image(html, 390, stylesheet_origin=URL)
        self.assertEqual([profile['width'] for profile in info['profiles']], list(site_screenshots.PROFILES))
        self.assertEqual((info['first_error'], info['attempts'], info['loaded'], info['skipped']), ('timeout', 2, 1, 1))
        self.assertNotIn('private path', str(info))
        self.assertTrue(image.startswith(b'\x89PNG'))
        request.assert_called_once()
        self.assertTrue(request.call_args.kwargs['same_origin'])
        self.assertEqual(request.call_args.args[0], 'https://example.vercel.app/body.css')
        self.assertEqual([call.kwargs['software'] for call in self.session.call_args_list], [False, True])
        self.assertTrue(self.browser.photograph_embedded.call_args.kwargs['direct'])

    def test_invalid_png_does_not_become_a_valid_screenshot(self):
        self.browser.photograph_embedded.return_value = 'YWJj'
        info, data = reference_layout.capture_image(HTML, 390)
        self.assertIsNone(data)
        self.assertEqual((info['reason'], info['attempts']), ('format', 2))
        self.assertEqual(self.session.call_count, 2)
        self.browser.photograph_embedded.return_value = png()
        self.assertIsNone(reference_layout.capture_image(HTML, 768)[1])

    def test_preserve_frame_when_optional_measurement_fails(self):
        self.browser.call.return_value = {'exceptionDetails': {'text': 'secret'}}
        result, data = reference_layout.capture_image(HTML, 390)
        self.assertTrue(data)
        self.assertEqual(result['measurement_error'], 'measurement')
        self.assertNotIn('secret', str(result))
        self.assertNotIn('profiles', result)

    def test_busy_browser_missing_and_invalid_width(self):
        self.program.return_value = ''
        info, _ = reference_layout.capture_image(HTML, 390)
        self.assertEqual(info['reason'], 'browser')
        with site_screenshots.WORKER:
            info, _ = reference_layout.capture_image(HTML, 390)
            self.assertEqual(info['reason'], 'busy')
        with self.assertRaises(ValueError):
            reference_layout.capture_image(HTML, True)
        self.session.assert_not_called()


class ReferenceTests(TestCase):
    def setUp(self):
        self.store = self.enterContext(make_server(self.enterContext(TemporaryDirectory()))).store
        self.id, self.other = [r['id'] for r in self.store.list()[:2]]
        self.project = self.store.get(self.id)

    def save(self, address=URL, mode='url', **extra):
        public = dict(competitors.summarize(HTML, address), **extra)
        with self.store.connect() as db:
            return competitors.store_snapshot(db, self.id, address, dict(public=public, input=mode))

    def test_preset_urls_match_spec_and_platform_uses_hostname_boundary(self):
        spec = (Path(__file__).resolve().parents[1] / 'SPECIFICATION.md').read_text(encoding='utf-8')
        self.assertEqual(re.findall(r'^\d+\. (https://\S+)\s*$', spec, re.M), list(reference_analysis.REFERENCES))
        self.assertEqual(reference_analysis.platform('https://www.foo.vercel.app/'), 'Vercel')
        for address in ['https://vercel.app.example/', 'https://evilvercel.app/', 'https://site.org/vercel.app']:
            self.assertEqual(reference_analysis.platform(address), '')

    def test_patterns_do_not_replace_a_study_snapshot_with_newer_evidence(self):
        with self.store.connect() as db:
            study = studies.create(db, self.project, dict(revision=self.project['revision'], urls=[URL, URL + '/other']))
        with patch('competitors.fetch_html', return_value=(HTML, URL)):
            studies.step(self.store, self.id, dict(study=study['id'], url=URL))
        self.save(words=28)
        self.save(URL + '/more', words=30)
        self.save(mode='html', words=15)
        with self.store.connect() as db, patch('competitors.fetch_html') as network:
            latest = reference_analysis.compare(db, self.id, {})
            self.assertEqual(latest['summary']['median_words'], 29)
            self.assertEqual(latest['summary']['blocks']['footer'], 2)
            self.assertEqual(latest['summary']['hosting'], {'Vercel': 2})
            self.assertEqual(latest['summary']['measured'], 0)
            self.assertEqual(reference_analysis.compare(db, self.id, dict(source='html'))['summary']['median_words'], 15)
            data = dict(study=study['id'])
            current = reference_analysis.compare(db, self.id, data)
            self.assertEqual(len(current['rows']), 1)
            self.assertNotEqual(current['rows'][0]['words'], 28)
            self.assertEqual(current['waiting'], [URL + '/other'])
            db.execute('DELETE FROM competitor_snapshots WHERE id=?', (current['rows'][0]['snapshot'],))
            self.assertEqual(reference_analysis.compare(db, self.id, data)['expired'], [URL])
            self.assertEqual(reference_analysis.compare(db, self.other, {})['rows'], [])
            with self.assertRaises(KeyError):
                reference_analysis.compare(db, self.other, data)
            network.assert_not_called()

    def test_file_does_not_enable_stylesheet_requests_even_with_live_flags(self):
        html = (HTML + '<link rel="stylesheet" href="/sheet.css">').encode()
        with patch('reference_layout.capture_image', return_value=({}, None)) as image, patch('importer.fetch_resource') as net:
            competitors.capture(self.project, self.store.assets, dict(url=URL, width=390, styles=True, rdap=True, site_files=True), html)
            self.assertEqual(image.call_args.kwargs['stylesheet_origin'], '')
            net.assert_not_called()

    def paths(self):
        a = self.save(sitemap=dict(complete=True, paths=['/old', '/current', '//else.example/x']))
        b = self.save(sitemap=dict(complete=True, paths=['/current']))
        return dict(before=a['snapshot'], after=b['snapshot'], path='/old', confirmed=True)

    def test_removed_paths_check_requires_project_history_and_confirmation(self):
        data = self.paths()
        with patch('competitor_paths.fetch_resource') as request:
            for changed in [dict(path='/current'), dict(path='//else.example/x'), dict(path='/other'),
                            dict(confirmed=1), dict(before=data['after'], after=data['before'])]:
                with self.assertRaises(ValueError):
                    competitor_paths.check(self.store, self.id, dict(data, **changed))
            with self.assertRaises(KeyError):
                competitor_paths.check(self.store, self.other, data)
            request.assert_not_called()

    def test_removed_paths_record_only_status_and_reopen(self):
        data = self.paths()
        for chain, state in [([404], 'missing'), ([410], 'missing'), ([200], 'available'), ([403], 'restricted'),
                             ([301, 200], 'redirected'), ([502], 'unknown'), ([], 'unknown')]:
            def fetch(address, kind, limit, **options):
                self.assertEqual(address, 'https://example.vercel.app/old')
                self.assertTrue(options['same_origin'])
                self.assertIsNone(kind)
                if not chain:
                    raise ValueError('secret network failure')
                options['status_chain'].extend(chain)
                options['observation'].update(status=chain[-1], url=URL + '?private')

            with patch('competitor_paths.fetch_resource', side_effect=fetch):
                result = competitor_paths.check(self.store, self.id, data)
            self.assertEqual(result['state'], state)
            self.assertNotIn('private', str(result))
            with self.store.connect() as db:
                self.assertEqual(competitor_paths.saved(db, self.id, data['before'], data['after']), [result])
                self.assertEqual(competitor_paths.saved(db, self.other, data['before'], data['after']), [])
        self.assertEqual(self.store.get(self.id), self.project)

    def test_maps_with_query_strings_are_not_complete_path_inventories(self):
        xml = b'<urlset><url><loc>https://example.vercel.app/path?id=7</loc></url></urlset>'
        with patch('competitor_evidence.fetch_resource', return_value=(xml,URL,'utf-8')):
            self.assertFalse(competitor_evidence.site_files(URL)['sitemap']['complete'])
