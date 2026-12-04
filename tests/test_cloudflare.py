from pathlib import Path
import unittest
from unittest.mock import patch

from cloudflare_pages import pack, publish, summarize
from presets import presets

IDENT = 'ff448a2d-3dbc-4830-9a3b-be88e0231c19'
CREDENTIALS = {'token': 'sample-token', 'account': 'f' * 32, 'project': 'existing-site'}

class CloudflareTests(unittest.TestCase):
    def test_hash_matches_cloudflare_reference_vector(self):
        manifest, assets = pack({'index.html': b'hello world'})
        self.assertEqual(manifest, {'/index.html': 'b21ba0581fdc5f20b592c79af3d230e2'})
        self.assertEqual(assets[manifest['/index.html']]['metadata']['contentType'], 'text/html')

    def test_preview_upload_checks_target_and_hashes_before_deploy(self):
        project = dict(presets()[0], id='a' * 32, base='https://example.com')
        manifest, assets = pack({'index.html': b'hello world'})
        known = manifest['/index.html']
        deploy = {'id': IDENT, 'environment': 'preview', 'url': 'https://hash.existing-site.pages.dev',
                  'latest_stage': {'name': 'deploy', 'status': 'success'}}
        with patch('cloudflare_pages.pack', return_value=(manifest, assets)), patch('cloudflare_pages.api', side_effect=[
            {'name': 'existing-site', 'production_branch': 'main'},
            {'jwt': 'ephemeral.fake.jwt'}, [known], None, None, deploy
        ]) as service:
            result = publish(project, Path('web/assets'), CREDENTIALS)
        self.assertEqual(result['branch'], 'seo-hub-preview-' + 'a' * 12)
        self.assertEqual(result['status'], 'SUCCESS')
        self.assertEqual(service.call_args_list[3].args[2], 'ephemeral.fake.jwt')
        payload = service.call_args_list[-1].args[3]
        self.assertIn(b'X-Robots-Tag: noindex', payload)
        self.assertIn(known.encode(), payload)
        self.assertNotIn(b'sample-token', payload)

    def test_matching_production_branch_is_rejected_before_upload(self):
        project = dict(presets()[0], id='a' * 32)
        with patch('cloudflare_pages.api', return_value={
            'name': 'existing-site', 'production_branch': 'seo-hub-preview-' + 'a' * 12
        }) as service, self.assertRaises(ValueError):
            publish(project, Path('web/assets'), CREDENTIALS)
        self.assertEqual(service.call_count, 1)

    def test_live_preview_link_must_be_pages_dev(self):
        row = {'id': IDENT, 'environment': 'preview', 'url': 'https://hash.site.pages.dev.example.com',
               'latest_stage': {'name': 'build', 'status': 'success'}}
        self.assertEqual(summarize(row)['url'], '')
        self.assertEqual(summarize(row)['status'], 'ACTIVE')
