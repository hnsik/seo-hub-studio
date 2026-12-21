from base64 import b64decode
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from presets import presets
from publishing import preview_files, publish, summarize

class PublishingTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.project = presets()[0]
        self.project['base'] = 'https://example.org'
        self.credentials = {'token': 'sample-token', 'target': 'prj_example', 'team': 'team_example'}

    def test_preview_disallows_indexing_and_includes_assets(self):
        files = {entry['file']: b64decode(entry['data']) for entry in preview_files(self.project, self.directory)}
        self.assertIn('assets/crash.webp', files)
        self.assertIn(b'Disallow: /', files['robots.txt'])
        self.assertIn(b'noindex', files['index.html'])
        self.assertNotIn(b'rel="canonical"', files['index.html'])
        self.assertNotIn('sitemap.xml', files)

    def test_checks_target_before_submitting_preview(self):
        with patch('publishing.api_request', side_effect=[
            {'id': 'prj_example', 'name': 'preview-project'},
            {'id': 'dpl_example', 'readyState': 'QUEUED', 'url': 'preview-project.vercel.app'},
        ]) as api:
            result, project, team = publish(self.project, self.directory, self.credentials)
        self.assertEqual((project, team), ('prj_example', 'team_example'))
        self.assertEqual(result['status'], 'QUEUED')
        self.assertEqual(api.call_args_list[0].args[:2], ('GET', '/v9/projects/prj_example'))
        self.assertEqual(api.call_args_list[1].args[:2], ('POST', '/v13/deployments'))
        body = api.call_args_list[1].args[-1]
        self.assertEqual(body['project'], 'prj_example')
        self.assertNotIn('target', body)
        self.assertNotIn('token', body)

    def test_rejects_unconfirmed_project(self):
        with patch('publishing.api_request', return_value={'id': 'prj_other', 'name': 'other'}) as api:
            with self.assertRaises(ValueError):
                publish(self.project, self.directory, self.credentials)
        self.assertEqual(api.call_count, 1)

    def test_production_requires_typed_domain_and_verified_attachment(self):
        raw = dict(self.credentials, mode='production', confirmation='example.org')
        with patch('publishing.api_request') as api:
            with self.assertRaises(ValueError):
                publish(self.project, self.directory, dict(raw, confirmation='other.example'))
            api.assert_not_called()
        with patch('publishing.api_request', side_effect=[
            {'id': 'prj_example', 'name': 'preview-project'},
            {'name': 'example.org', 'verified': False},
        ]) as api:
            with self.assertRaises(ValueError):
                publish(self.project, self.directory, raw)
            self.assertEqual(api.call_count, 2)
        with patch('publishing.api_request', side_effect=[
            {'id': 'prj_example', 'name': 'preview-project'},
            {'name': 'example.org', 'verified': True},
            {'id': 'dpl_prod', 'readyState': 'QUEUED', 'url': 'preview-project.vercel.app'},
        ]) as api:
            result, _, _ = publish(self.project, self.directory, raw)
        self.assertEqual(result['domain'], 'example.org')
        self.assertIn('/domains/example.org', api.call_args_list[1].args[1])
        body = api.call_args_list[2].args[-1]
        self.assertEqual(body['target'], 'production')
        files = {item['file']: b64decode(item['data']) for item in body['files']}
        self.assertIn('sitemap.xml', files)
        self.assertNotIn(b'noindex', files['index.html'])
        self.assertNotIn('vercel.json', files)

    def test_untrusted_status_url_is_ignored(self):
        response = {'id': 'dpl_good', 'readyState': 'READY', 'url': 'vercel.app.attacker.net'}
        self.assertEqual(summarize(response, 'dpl_good')['url'], '')
        with self.assertRaises(ValueError):
            summarize(response, 'dpl_other')
