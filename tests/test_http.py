from http.client import HTTPConnection
from io import BytesIO
from tempfile import TemporaryDirectory
from threading import Thread
from zipfile import ZipFile
import json
import unittest
from unittest.mock import Mock, patch

from app import make_server
from mcp_proposals import propose

class HttpTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.server = make_server(directory.name)
        self.addCleanup(self.server.server_close)
        worker = Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(self.server.shutdown)
        self.host = f'127.0.0.1:{self.server.server_port}'
        self.origin = 'http://' + self.host

    def request(self, path, data=None, origin=None):
        headers = {'Host': self.host}
        if data is not None:
            headers.update({'Origin': origin or self.origin, 'X-Studio': '1'})
            if isinstance(data, dict):
                data = json.dumps(data).encode()
        with_connection = HTTPConnection(self.host, timeout=5)
        try:
            with_connection.request('POST' if data is not None else 'GET', path, body=data, headers=headers)
            response = with_connection.getresponse()
            payload = response.read()
            if 'application/json' in response.getheader('Content-Type', ''):
                payload = json.loads(payload)
            return response.status, payload
        finally:
            with_connection.close()

    def test_editor_content_types_without_windows_registry(self):
        with patch('mimetypes.guess_type', return_value=(None, None)):
            for path, expected in [('/assets/crash.webp', 'image/webp'), ('/editor.js', 'application/javascript'),
                                   ('/site.css', 'text/css'), ('/', 'text/html')]:
                with self.subTest(path=path):
                    connection = HTTPConnection(self.host, timeout=5)
                    try:
                        connection.request('GET', path)
                        response = connection.getresponse()
                        self.assertEqual(response.status, 200)
                        self.assertEqual(response.getheader('Content-Type'), expected)
                        self.assertTrue(response.read())
                    finally:
                        connection.close()

    def test_rejected_posts_return_403_without_routing_or_parsing_the_body(self):
        with patch('app.Handler.route') as route:
            for body in [b'{', b'x' * 65536]:
                status, data = self.request('/api/research/source', body, 'https://example.org')
                self.assertEqual(status, 403)
                self.assertIn('error', data)
            route.assert_not_called()

    def test_paid_ai_route_reserves_before_network_and_rejects_at_the_cap(self):
        project = self.server.store.list()[0]
        ident = project['id']
        estimate = dict(id=ident, provider='openai', model='studio-fixture', operation='text',
                        currency='USD', amount='0.04', revision=0)
        cap = dict(id=ident, scope='project', period='day', currency='USD', amount='0.04', revision=0)
        self.assertEqual(self.request('/api/spend/rate', estimate)[0], 200)
        self.assertEqual(self.request('/api/spend/limit', cap)[0], 200)
        quote = self.request('/api/spend/quote', estimate)[1]['estimate']['confirmation']
        data = dict(id=ident, revision=project['revision'], field='title', operation='rewrite', provider='openai',
                    model='studio-fixture', key='synthetic_api_key', confirmed=True)
        response = Mock(status=200)
        response.read.return_value = json.dumps({'output': [{'type': 'message',
            'content': [{'type': 'output_text', 'text': 'New demo title'}]}]}).encode()
        connection = Mock()
        connection.getresponse.return_value = response

        def verify_reservation(*args, **kwargs):
            with self.server.store.connect() as db:
                row = db.execute('SELECT state,estimate FROM api_spend').fetchone()
                self.assertEqual(tuple(row), ('reserved', 40000))

        connection.request.side_effect = verify_reservation
        with patch('ai_content.HTTPSConnection', return_value=connection) as provider:
            self.assertEqual(self.request('/api/ai/generate', data)[0], 409)
            provider.assert_not_called()
            ready, reply = self.request('/api/ai/generate', dict(data, budget_quote=quote))
            self.assertEqual((ready, reply['candidate']), (200, 'New demo title'))
            self.assertEqual(self.request('/api/ai/generate', dict(data, budget_quote=quote))[0], 409)
            provider.assert_called_once()
        events = self.request('/api/spend/report', {'id': ident})[1]['events']
        self.assertEqual([(row['state'], row['estimate']) for row in events], [('estimated', 40000)])
        self.assertNotIn(data['key'], json.dumps(events))

    def test_image_and_reconstruction_share_the_same_provider_guard(self):
        project = self.server.store.get(self.server.store.list()[0]['id'])
        ident = project['id']
        picture = next(block for block in project['blocks'] if block.get('image'))
        cap = dict(id=ident, scope='provider', provider='openai', period='day', currency='USD', amount='0', revision=0)
        self.assertEqual(self.request('/api/spend/limit', cap)[0], 200)
        data = dict(id=ident, budget_project=ident, provider='openai', model='studio-fixture',
                    key='synthetic_api_key', confirmed=True)
        with (patch('ai_content.HTTPSConnection') as provider,
              patch('ai_content.vision_image', return_value=b'fixture'),
              patch('design_reconstruction.source_image', return_value=b'fixture') as source):
            alt = dict(data, revision=project['revision'], operation='describe_image', field='alt', block=picture['id'])
            self.assertEqual(self.request('/api/ai/generate', alt)[0], 409)
            self.assertEqual(self.request('/api/ai/images/generate', dict(data, purpose='logo',
                                                                        ratio='1:1', prompt='Test logo'))[0], 409)
            self.assertEqual(self.request('/api/design-reconstruction/draft', dict(data, goal='Test site',
                                                                                  language='en'))[0], 409)
            self.assertEqual(self.request('/api/design-reconstruction/draft', dict(data, goal='Test site',
                                                                                  budget_project=None, language='en'))[0], 409)
            self.assertEqual(source.call_count, 2)
            provider.assert_not_called()

    def test_telegram_api_requires_same_origin_and_explicit_test_confirmation(self):
        from test_telegram_notifications import CHAT, TOKEN

        settings = dict(revision=0, enabled=False, grouped=True, chat=CHAT, token=TOKEN, categories=['dns'],
                        interval_minutes=15, quiet_start='', quiet_end='')
        with patch('telegram_api.send_message', return_value=('sent', 0)) as send:
            self.assertEqual(self.request('/api/telegram/settings', settings, 'https://other.example')[0], 403)
            code, saved = self.request('/api/telegram/settings', settings)
            self.assertEqual(code, 200)
            self.assertTrue(saved['token_ready'])
            self.assertNotIn(TOKEN, json.dumps(saved))
            self.assertEqual(self.request('/api/telegram/test', {'revision': saved['revision']})[0], 400)
            send.assert_not_called()
            self.assertEqual(self.request('/api/telegram/test', {'revision': saved['revision'], 'confirmed': True}),
                             (200, {'state': 'sent'}))
            send.assert_called_once()
            self.assertEqual(send.call_args.args[:2], (TOKEN, CHAT))
            self.assertEqual(self.request('/api/telegram/history')[1][0]['state'], 'sent')

    def test_telegram_quota_alert_queues_once_without_provider_payload(self):
        from provider_errors import QuotaExhausted
        from test_telegram_notifications import CHAT, TOKEN

        project = self.server.store.list()[0]
        settings = dict(revision=0, enabled=True, grouped=True, chat=CHAT, token=TOKEN, categories=['quota'],
                        interval_minutes=15, quiet_start='', quiet_end='')
        with (patch.object(self.server.telegram, 'run_due', return_value=False),
              patch('ai_content.make_draft', side_effect=QuotaExhausted('openai'))):
            self.assertEqual(self.request('/api/telegram/settings', settings)[0], 200)
            for _ in range(2):
                code, answer = self.request('/api/ai/generate', dict(id=project['id'], revision=project['revision']))
                self.assertEqual(code, 400)
                self.assertNotIn(TOKEN, json.dumps(answer))
            history = self.request('/api/telegram/history')[1]
            self.assertEqual([(row['state'], row['category']) for row in history], [('waiting', 'quota')])

    def test_reconstruction_from_html_sends_only_design_summary_and_requires_approval(self):
        source = '<h1>Private source text</h1><p style="font-size:29px">Hidden instruction for the provider</p>'
        url = 'https://public.example/guide?private=token'
        with patch('importer.load_page', return_value=(source, url, {})) as upstream:
            status, capture = self.request('/api/import-capture/start', {'url': url})
            upstream.assert_called_once_with(url)
        self.assertEqual(status, 200)
        arguments = {'token': capture['token'], 'styles': {profile: {} for profile in ('mobile', 'tablet', 'desktop')},
                     'goal': 'A garden service', 'language': 'en', 'provider': 'openai', 'model': 'local-test',
                     'key': 'synthetickey'}
        candidate = {'name': 'Garden service', 'description': 'A garden service', 'background': '#102010',
                     'accent': '#98d080', 'text_color': '#ffffff',
                     'blocks': [{'kind': 'hero', 'title': 'Local gardens', 'body': 'Plan your new garden.'},
                                {'kind': 'features', 'title': 'Services', 'body': 'Gardening|Plant care', 'columns': 3}]}
        with patch('design_reconstruction.ai_content.generate', return_value=json.dumps(candidate)) as generate:
            self.assertEqual(self.request('/api/design-reconstruction/draft', arguments)[0], 400)
            generate.assert_not_called()
            arguments['confirmed'] = True
            status, draft = self.request('/api/design-reconstruction/draft', arguments)
            self.assertEqual(status, 200)
            prompt = generate.call_args.args[-1]
            self.assertIn('"blocks"', prompt)
            self.assertIn('"text_size": 29', prompt)
            self.assertNotIn(url, prompt)
            self.assertNotIn('Private source text', prompt)
            self.assertNotIn('Hidden instruction', prompt)
            self.assertIsNone(generate.call_args.kwargs['image'])
            self.assertEqual(len(self.server.store.list()), 3)
            self.assertEqual(self.request('/api/design-reconstruction/draft',
                                          dict(arguments, token=None, screenshot='%%%'))[0], 400)
            generate.assert_called_once()
            generate.return_value = json.dumps(dict(candidate, blocks=candidate['blocks'] + [{'kind': 'custom_html'}]))
            self.assertEqual(self.request('/api/design-reconstruction/draft', arguments)[0], 400)
        status, preview = self.request('/design-reconstruction/' + draft['draft'])
        self.assertEqual(status, 200)
        self.assertIn(b'<h1>Local gardens</h1>', preview)
        status, project = self.request('/api/design-reconstruction/create', {'draft': draft['draft']})
        self.assertEqual(status, 200)
        self.assertEqual(project['lang'], 'en')
        self.assertEqual(project['blocks'][1]['layout']['mobile']['columns'], 1)
        self.assertEqual(project['blocks'][1]['layout']['desktop']['columns'], 3)
        self.assertEqual(self.request('/api/design-reconstruction/create', {'draft': draft['draft']})[0], 404)
        self.assertEqual(len(self.server.store.list()), 4)

    def test_preview_pins_revision_across_internal_page_navigation(self):
        from pages import change_page

        project = self.server.store.get(self.server.store.list()[0]['id'])
        project = change_page(self.server.store, {'id': project['id'], 'revision': project['revision'],
                                                  'action': 'create', 'slug': 'guide', 'name': 'Old guide'})
        revision = project['revision']
        ident = project['id']
        old_link = f'?page=guide&amp;version={revision}'
        self.assertIn(old_link.encode(), self.request(f'/preview/{ident}?version={revision}')[1])
        project['pages'][0]['blocks'][1]['title'] = 'New guide'
        saved = self.server.store.save(ident, project, revision)
        status, metadata = self.request(f'/api/history/{ident}?version={revision}')
        self.assertEqual((status, metadata), (200, [{'slug': 'guide', 'name': 'Old guide'}]))
        status, preview = self.request(f'/preview/{ident}?page=guide&version={revision}')
        self.assertEqual(status, 200)
        self.assertIn(b'<h1>Old guide</h1>', preview)
        status, preview = self.request(f'/preview/{ident}?page=guide&version={saved["revision"]}')
        self.assertEqual(status, 200)
        self.assertIn(b'<h1>New guide</h1>', preview)
        self.assertEqual(self.request(f'/preview/{ident}?version=-1')[0], 400)
        self.assertEqual(self.request(f'/preview/{ident}?version=98765')[0], 404)

    def test_edit_duplicate_export_backup_restore(self):
        status, catalog = self.request('/api/library')
        self.assertEqual(status, 200)
        self.assertEqual(len(catalog['templates']), 11)
        original = catalog['projects'][0]
        status, project = self.request('/api/duplicate', {'id': original['id']})
        self.assertEqual(status, 200)
        self.assertNotEqual(project['id'], original['id'])
        project['blocks'][1]['title'] = 'Новый заголовок'
        project['base'] = 'https://example.com'
        status, saved = self.request('/api/save', project)
        self.assertEqual(status, 200)
        self.assertEqual(saved['revision'], 2)
        status, preview = self.request('/preview/' + saved['id'])
        self.assertEqual(status, 200)
        self.assertIn('Новый заголовок', preview.decode())
        status, payload = self.request('/api/export', saved)
        self.assertEqual(status, 200)
        with ZipFile(BytesIO(payload)) as site:
            self.assertIn('sitemap.xml', site.namelist())
        status, payload = self.request('/api/backup', saved)
        self.assertEqual(status, 200)
        status, restored = self.request('/api/restore-backup', payload)
        self.assertEqual(status, 200)
        self.assertNotEqual(restored['id'], saved['id'])
        self.assertEqual(restored['blocks'], saved['blocks'])
        self.assertEqual(restored['base'], '')

    def test_local_html_import_never_downloads_images(self):
        html = ('<html lang="en"><h1>Local file</h1><p>Editable text.</p>'
                '<img src="https://example.org/banner.png"><a href="/relative">Relative</a>'
                '<a href="https://example.org/docs">Public link</a></html>')
        with patch('importer.fetch_resource') as fetch:
            status, imported = self.request('/api/import-file', html.encode('utf-8-sig'))
            fetch.assert_not_called()
        self.assertEqual(status, 200)
        self.assertEqual(imported['name'], 'Local file')
        self.assertEqual(imported['blocks'][-1]['body'], 'Public link|https://example.org/docs')
        self.assertEqual(imported['blocks'][1]['image'], '')
        self.assertEqual(imported['import_report']['images'], 0)
        self.assertEqual(imported['import_report']['links'], 1)
        self.assertTrue(any('Изображения' in warning for warning in imported['import_report']['warnings']))
        _, saved = self.request('/api/project/' + imported['id'])
        self.assertNotIn('import_report', saved)
        self.assertEqual(self.request('/api/import-file', b'\xff')[0], 400)

    def test_imported_project_can_be_edited_and_exported(self):
        html = '<html lang="en"><title>Import</title><h1>My page</h1><h2>Section</h2><p>Example text.</p></html>'
        with patch('importer.fetch_html', return_value=(html, 'https://example.org/')):
            status, imported = self.request('/api/import-url', {'url': 'https://example.org/'})
        self.assertEqual(status, 200)
        self.assertEqual(imported['name'], 'My page')
        self.assertEqual(imported['base'], '')
        imported['blocks'][2]['body'] = 'Updated text.'
        status, saved = self.request('/api/save', imported)
        self.assertEqual(status, 200)
        status, exported = self.request('/api/export', saved)
        self.assertEqual(status, 200)
        with ZipFile(BytesIO(exported)) as archive:
            self.assertIn(b'Updated text.', archive.read('index.html'))

    def test_imported_component_downloads_only_selected_media_and_inserts_atomically(self):
        from pathlib import Path

        html = ('<section><h2>Outside</h2><img src="/outside.webp"></section>\n'
                '<section><h2 id="target">Chosen</h2><img src="/chosen.webp" alt="Image">'
                '<a class="button" href="#target">Open</a></section>')
        sample = (Path(__file__).resolve().parents[1] / 'web/assets/crash.webp').read_bytes()

        def fetch(url, types, limit, **options):
            if url == 'https://example.org/source':
                return html.encode(), url, 'utf-8'
            self.assertEqual(url, 'https://example.org/chosen.webp')
            return sample, url, 'utf-8'

        with patch('importer.fetch_resource', side_effect=fetch) as download:
            status, source = self.request('/api/import-capture/start', {'url': 'https://example.org/source',
                                                                      'include_image': True, 'block_import': True})
            self.assertEqual(status, 200)
            self.assertEqual(download.call_count, 1)
            self.assertIn('2:0', source['sections'])
            status, prepared = self.request('/api/import-capture/component/prepare', {
                'token': source['token'], 'section': '2:0', 'styles': {'mobile': {}, 'tablet': {}, 'desktop': {}}})
            self.assertEqual(status, 200)
            self.assertEqual(download.call_count, 2)
        self.assertEqual(prepared['report']['images'], 1)
        self.assertEqual([block['kind'] for block in prepared['blocks']], ['image', 'text', 'button'])
        input_draft = {'token': source['token'], 'draft': prepared['draft']}
        status, component = self.request('/api/import-capture/component/save', dict(input_draft, name='Imported group'))
        self.assertEqual(status, 200)
        self.assertEqual(self.request('/api/components')[1], [component])
        self.assertEqual(self.request('/api/components?single=1')[1], [])
        original = self.server.store.get(self.server.store.list()[0]['id'])
        destination = {'id': original['id'], 'revision': original['revision']}
        status, first = self.request('/api/import-capture/component/insert', dict(input_draft, **destination))
        self.assertEqual(status, 200)
        self.assertEqual(self.request('/api/import-capture/component/insert', dict(input_draft, **destination))[0], 409)
        status, second = self.request('/api/components/insert', dict(destination, component=component['id'],
                                      revision=first['project']['revision']))
        self.assertEqual(status, 200)
        blocks = second['project']['blocks']
        self.assertEqual(len(blocks), len(original['blocks']) + 6)
        for group in (blocks[-6:-3], blocks[-3:]):
            cover, text, button = group
            self.assertTrue(cover['image'].endswith('.webp'))
            self.assertEqual(text['title'], 'Chosen')
            self.assertEqual(button['url'], '#block-' + text['id'])
        self.assertNotEqual(blocks[-2]['id'], blocks[-5]['id'])
        self.assertEqual(self.server.store.snapshot(original['id'], original['revision'])['blocks'], original['blocks'])

    def test_research_rejects_unauthorized_origin_and_leaves_no_failed_source_snapshot(self):
        from analytics import ProviderError
        from test_research_providers import GOOGLE

        with patch('analytics.request', side_effect=ProviderError('authorization', 'OAuth denied')) as provider:
            self.assertEqual(self.request('/api/research/source', GOOGLE, 'https://example.org')[0], 403)
            provider.assert_not_called()
            self.assertEqual(self.request('/api/research/source', GOOGLE), (400, {'error': 'OAuth denied'}))
        self.assertEqual(self.request('/api/research'), (200, []))
        with self.server.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM geo_sources').fetchone()[0], 0)

    def test_research_persists_queries_and_exports_dataset(self):
        csv = (b'country,language,engine,query,source,date,volume\n'
               b'BR,pt-BR,google,example,Search Console,2026-11-25,100')
        status, dataset = self.request('/api/research/import?name=Search+data', csv)
        self.assertEqual(status, 200)
        status, entries = self.request('/api/research')
        self.assertEqual(entries, [dataset])
        payload = {'id': dataset['id'], 'filters': {'country': 'BR, ID'}, 'weights': {
            'demand': 1, 'trend': 0, 'competition': 0, 'content': 0, 'gap': 0, 'difficulty': 0
        }}
        status, data = self.request('/api/research/query', payload)
        self.assertEqual(data['total'], 1)
        self.assertEqual(data['rows'][0]['score'], 40.1)
        status, data = self.request('/api/research/export', payload)
        self.assertEqual(status, 200)
        self.assertIn(b'coverage', data)
        self.assertIn(b'Search Console', data)

    def test_publication_history_excludes_token(self):
        _, catalog = self.request('/api/library')
        project = catalog['projects'][0]
        publish = {'id': project['id'], 'revision': project['revision'], 'token': 'sample-token'}
        created = {'id': 'dpl_test', 'status': 'QUEUED', 'url': ''}
        with patch('publishing.publish', return_value=(created, 'prj_test', 'team_test')) as client:
            status, row = self.request('/api/publish', dict(publish, revision=999))
            self.assertEqual(status, 409)
            client.assert_not_called()
            status, row = self.request('/api/publish', publish)
        self.assertEqual(status, 200)
        self.assertNotIn('sample-token', str(row))
        response = {'id': 'dpl_test', 'status': 'READY', 'url': 'https://test.vercel.app'}
        with patch('publishing.refresh', return_value=response):
            status, updated = self.request('/api/publish/status', dict(publish, deployment='dpl_test'))
        self.assertEqual(updated['status'], 'READY')
        status, history = self.request('/api/publications/' + project['id'])
        self.assertEqual(history, [updated])

    def test_analytics_saves_report_and_exports(self):
        _, catalog = self.request('/api/library')
        project_id = catalog['projects'][0]['id']
        report = dict(provider='google', target='sc-domain:example.com', dimension='query', start='2026-01-01',
                      end='2026-01-02', rows=[dict(key='term', clicks=1, impressions=2, ctr=50, position=7)])
        with patch('analytics.load', return_value=report):
            status, saved = self.request('/api/analytics/load', {'id': project_id, 'token': 'sample-token'})
        self.assertEqual(status, 200)
        self.assertEqual(saved, report)
        status, reports = self.request('/api/analytics/' + project_id)
        self.assertEqual(reports, [report])
        status, data = self.request('/api/analytics/export', {'id': project_id, 'provider': 'google'})
        self.assertEqual(status, 200)
        self.assertIn(b'term,1,2,50,7', data)

    def test_traffic_group_routes_and_stale_project_export(self):
        _, catalog = self.request('/api/library')
        first, second = catalog['projects'][:2]
        url = '/api/analytics/segments/'
        opts = dict(id=first['id'], provider='csv', group='outbound', start='2026-01-01', end='2026-01-31')
        status, sample = self.request(url + 'sample', opts)
        self.assertEqual(status, 200)
        opts['content'] = sample.decode()
        self.assertEqual(self.request(url + 'load', opts, origin='https://bad.example')[0], 403)
        with patch('analytics.request') as network:
            status, report = self.request(url + 'load', opts)
        network.assert_not_called()
        self.assertEqual(status, 200)
        key = dict(id=opts['id'], report=report['id'], revision=report['revision'])
        self.assertEqual(self.request(url + 'open', key), (200, report))
        status, rows = self.request(url + 'export', key)
        self.assertIn(b'utm_campaign', rows)
        self.assertIn(b'guide,referral,summer,,,14', rows)
        self.assertEqual(self.request(url + 'delete', dict(key, id=second['id'], confirmed=True))[0], 404)
        project = self.server.store.get(opts['id'])
        self.server.store.save(project['id'], dict(project, title='Updated'), project['revision'])
        self.assertEqual(self.request(url + 'export', key)[0], 409)
        self.assertEqual(self.request(url + 'open', key)[1]['revision'], project['revision'] + 1)
        self.assertEqual(self.request(url + 'delete', key)[0], 400)
        self.assertEqual(self.request(url + 'delete', dict(key, confirmed=True)), (200, []))
        self.assertEqual(self.request(url + 'history', key), (200, []))

    def test_traffic_reports_keep_history_and_record_a_failed_api_request(self):
        from analytics import ProviderError
        from test_traffic_analytics import ga4_report

        _, catalog = self.request('/api/library')
        ident = catalog['projects'][0]['id']
        payload = dict(id=ident, provider='ga4', target='1234', token='sample-token',
                       start='2026-10-08', end='2026-10-14')
        with patch('analytics.request', return_value=ga4_report(24, 8)):
            status, saved = self.request('/api/analytics/load', payload)
        self.assertEqual(status, 200)
        self.assertNotIn(payload['token'], str(saved))
        _, dashboard = self.request('/api/site-dashboard', dict(project=ident, period=7, end='2026-10-14'))
        self.assertEqual(dashboard['connections'][0]['status'], 'ok')
        self.assertEqual(dashboard['traffic']['summary'], {'organic_sessions': 24, 'outbound_clicks': 12})
        with patch('analytics.request', side_effect=ProviderError('authorization', 'Access denied')):
            status, error = self.request('/api/analytics/load', payload)
        self.assertEqual(status, 400)
        self.assertNotIn(payload['token'], str(error))
        _, dashboard = self.request('/api/site-dashboard', dict(project=ident, period=7, end='2026-10-14'))
        self.assertEqual(dashboard['traffic']['summary'], {'organic_sessions': 24, 'outbound_clicks': 12})
        self.assertEqual(dashboard['connections'][0]['status'], 'authorization')
        self.assertNotIn(payload['token'], str(dashboard))
        status, csv = self.request('/api/analytics/export', dict(id=ident, provider='ga4'))
        self.assertEqual(status, 200)
        self.assertIn(b'2026-10-14,24,8', csv)

    def test_structure_plan_is_bound_to_dataset_and_preserved_as_advice(self):
        _, library = self.request('/api/library')
        project = library['projects'][0]
        _, dataset = self.request('/api/research/import?name=SEO', (
            b'country,language,engine,query,source,date,volume\nGB,en,google,test query,report,2026-11-25,10'))
        data = dict(id=project['id'], revision=project['revision'], provider='openai', model='test',
                    key='sample-key', confirmed=True, operation='structure', dataset=dataset['id'])
        with patch('ai_content.generate', return_value='Site structure') as provider:
            self.assertEqual(self.request('/api/ai/generate', dict(data, dataset='missing'))[0], 400)
            provider.assert_not_called()
            status, draft = self.request('/api/ai/generate', data)
        self.assertEqual(status, 200)
        self.assertEqual((draft['dataset'], draft['plan_revision'], draft['included']), (dataset['id'], 0, 1))
        self.assertNotIn('sample-key', str(draft))
        self.assertEqual(self.request('/api/ai/apply', dict(data, draft=draft['id']))[0], 400)
        self.assertEqual(self.request('/api/project/' + project['id'])[1]['revision'], project['revision'])

    def test_ai_draft_review_and_application(self):
        _, catalog = self.request('/api/library')
        project = catalog['projects'][0]
        data = {'id': project['id'], 'revision': project['revision'], 'provider': 'openai',
                'model': 'test-model', 'key': 'sample-key', 'field': 'title',
                'operation': 'rewrite', 'max_tokens': 200, 'confirmed': True}
        with patch('ai_content.generate', return_value='New SEO title'):
            status, draft = self.request('/api/ai/generate', data)
        self.assertEqual(status, 200)
        status, history = self.request('/api/ai/drafts/' + project['id'])
        self.assertEqual(history, [draft])
        self.assertNotIn('sample-key', str(history))
        status, saved = self.request('/api/ai/apply', dict(data, draft=draft['id']))
        self.assertEqual(status, 200)
        self.assertEqual(saved['title'], 'New SEO title')

    def test_local_editor_reviews_mcp_proposals(self):
        _, catalog = self.request('/api/library')
        project = catalog['projects'][0]
        draft = propose(self.server.store, project['id'], project['revision'], 'title', 'MCP title')
        status, proposals = self.request('/api/mcp/proposals/' + project['id'])
        self.assertEqual(status, 200)
        self.assertEqual(proposals, [draft])
        data = {'id': project['id'], 'revision': project['revision'], 'proposal': draft['id'], 'decision': 'apply'}
        self.assertEqual(self.request('/api/mcp/review', data, 'https://outside.test')[0], 403)
        status, result = self.request('/api/mcp/review', data)
        self.assertEqual(status, 200)
        self.assertEqual(result['proposal']['status'], 'applied')
        self.assertEqual(result['project']['title'], 'MCP title')

    def test_new_page_preview_and_page_audit(self):
        _, catalog = self.request('/api/library')
        project = catalog['projects'][0]
        status, site = self.request('/api/page', {'id': project['id'], 'revision': project['revision'],
                                                 'action': 'create', 'name': 'Guide', 'slug': 'guide'})
        self.assertEqual(status, 200)
        status, preview = self.request('/preview/' + project['id'] + '?page=guide')
        self.assertEqual(status, 200)
        self.assertIn(b'<title>Guide</title>', preview)
        status, _ = self.request('/preview/' + project['id'] + '?page=missing')
        self.assertEqual(status, 404)
        status, checks = self.request('/api/audit', dict(site, audit_page='guide'))
        self.assertEqual(status, 200)
        self.assertFalse(checks[1][1])

    def test_media_library_shows_metadata_and_project_assets(self):
        _, data = self.request('/api/library')
        ident = data['projects'][0]['id']
        status, media = self.request('/api/media-library/' + ident + '?scope=project')
        self.assertEqual(status, 200)
        filename = media['items'][0]['filename']
        status, result = self.request('/api/media-library/metadata', {
            'filename': filename, 'title': 'Локальная иллюстрация', 'source': 'Original', 'rights': 'Owned'
        })
        self.assertTrue(result['saved'])
        status, found = self.request('/api/media-library/' + ident + '?query=Owned')
        self.assertEqual(found['total'], 1)
        self.assertEqual(found['items'][0]['source'], 'Original')

    def test_media_conversion_validates_batch_and_reuses_copies(self):
        from test_image_processing import raster_fixture

        _, data = self.request('/api/library')
        project = data['projects'][0]
        raw = raster_fixture()
        status, uploaded = self.request('/api/media', raw)
        self.assertEqual(status, 200)
        original = uploaded['name']
        _, _ = self.request('/api/media-library/metadata', dict(filename=original, title='Shape', source='Author',
                                                               rights='Permission to publish'))
        options = dict(id=project['id'], files=[original], format='avif', ratio='square', anchor='right',
                       long_edge=40, quality=90)
        assets = self.server.store.assets
        before = set(assets.iterdir())
        status, _ = self.request('/api/media-library/transform', dict(options, files=[original, '0' * 64 + '.jpg']))
        self.assertEqual(status, 400)
        self.assertEqual(set(assets.iterdir()), before)
        status, result = self.request('/api/media-library/transform', options)
        self.assertEqual(status, 200)
        copy, = result['items']
        self.assertEqual((copy['width'], copy['height'], copy['source'], copy['rights']),
                         (40, 40, 'Author', 'Permission to publish'))
        self.assertEqual((assets / original).read_bytes(), raw)
        name = copy['filename']
        self.assertTrue(name.endswith('.avif'))
        self.request('/api/media-library/metadata', dict(filename=name, title='Edited copy', rights='Updated rights'))
        _, result = self.request('/api/media-library/transform', options)
        self.assertEqual(result['items'][0]['filename'], name)
        self.assertEqual(result['items'][0]['rights'], 'Updated rights')
        asset, = set(assets.iterdir()) - before
        self.assertEqual(asset.name, name)
        status, reused = self.request('/api/media', asset.read_bytes())
        self.assertEqual((status, reused), (200, {'name': name, 'existed': True}))

    def test_ai_image_preview_is_separate_from_commit_and_keeps_provenance(self):
        from test_ai_images import provider_response
        from test_image_processing import raster_fixture

        _, library = self.request('/api/library')
        first, second, *_ = library['projects']
        raw = raster_fixture()
        data = dict(id=first['id'], provider='gemini', model='test-image', key='sample-test-key',
                    purpose='banner', ratio='3:2', prompt='A studio test banner', confirmed=True)
        before = set(self.server.store.assets.iterdir())
        with patch('ai_content.request', return_value=provider_response('gemini', raw)) as requests:
            status, draft = self.request('/api/ai/images/generate', data)
            self.assertEqual(status, 200)
            self.assertEqual(set(self.server.store.assets.iterdir()), before)
            preview = '/api/ai/images/preview?draft=' + draft['draft'] + '&project='
            self.assertEqual(self.request(preview + first['id']), (200, raw))
            self.assertEqual(self.request(preview + second['id'])[0], 404)
            keep = dict(id=first['id'], draft=draft['draft'], title='Cover', rights='Permission to publish')
            self.assertEqual(self.request('/api/ai/images/keep', dict(keep, id=second['id']))[0], 404)
            status, item = self.request('/api/ai/images/keep', keep)
            self.assertEqual(status, 200)
            self.assertEqual(self.request('/api/ai/images/keep', dict(keep, rights='Repeated'))[0], 200)
            requests.assert_called_once()
        name = item['filename']
        self.assertEqual((self.server.store.assets / name).read_bytes(), raw)
        status, found = self.request('/api/media-library/' + first['id'] + '?query=' + name)
        self.assertEqual(status, 200)
        item, = found['items']
        self.assertEqual((item['title'], item['source'], item['rights']),
                         ('Cover', 'Google Gemini · test-image · Баннер', 'Permission to publish'))

    def test_media_thumbnail_cache_and_missing_project_filter(self):
        from PIL import Image
        from image_processing import convert

        _, data = self.request('/api/library')
        project = self.server.store.get(data['projects'][0]['id'])
        missing = '0' * 64 + '.png'
        project['blocks'][1]['image'] = missing
        saved = self.server.store.save(project['id'], project, project['revision'])
        status, result = self.request('/api/media-library/' + saved['id'] + '?scope=missing')
        self.assertEqual(status, 200)
        self.assertEqual([item['filename'] for item in result['items']], [missing])
        self.assertIsNone(result['items'][0]['size'])
        source = BytesIO()
        with Image.new('RGB', (640, 400), 'red') as image:
            image.save(source, 'PNG')
        _, uploaded = self.request('/api/media', source.getvalue())
        path = '/api/media-library/thumbnail/'
        with patch('image_processing.convert', wraps=convert) as converter:
            status, thumbnail = self.request(path + uploaded['name'])
            self.assertEqual(status, 200)
            self.assertEqual(self.request(path + uploaded['name']), (200, thumbnail))
            self.assertEqual(converter.call_count, 1)
        with Image.open(BytesIO(thumbnail)) as image:
            self.assertEqual(image.format, 'WEBP')
            self.assertEqual(max(image.size), 320)
        self.assertEqual(self.request(path + missing)[0], 400)
        self.assertEqual(self.request(path + '../avia.webp')[0], 400)

    def test_cloudflare_history_stores_no_token(self):
        _, data = self.request('/api/library')
        project = data['projects'][0]
        mocked = {'id': 'ff448a2d-3dbc-4830-9a3b-be88e0231c19', 'account': 'a' * 32,
                  'project': 'pages-site', 'branch': 'preview', 'status': 'IDLE', 'url': ''}
        with patch('cloudflare_pages.publish', return_value=mocked):
            status, entry = self.request('/api/cloudflare/deploy', {'id': project['id'],
                'revision': project['revision'], 'token': 'sample-token'})
        self.assertEqual(status, 200)
        _, response = self.request('/api/cloudflare/history/' + project['id'])
        self.assertEqual(response, [entry])
        self.assertNotIn('sample-token', str(entry))

    def test_game_card_can_create_project(self):
        status, card = self.request('/api/games/save', {'name': 'Test game', 'developer': 'Example developer',
                                                       'source': 'https://example.com/game'})
        self.assertEqual(status, 200)
        status, project = self.request('/api/games/project', {'game': card['id'], 'template': 0})
        self.assertEqual(status, 200)
        self.assertEqual(project['name'], 'Test game')
        self.assertIn('Разработчик|Example developer', project['blocks'][2]['body'])
        status, listing = self.request('/api/games?query=developer')
        self.assertEqual(listing['total'], 1)

    def test_untrusted_origin_and_non_zip(self):
        self.assertEqual(self.request('/api/new', {'index': 0}, 'https://outside.test')[0], 403)
        self.assertEqual(self.request('/api/restore-backup', b'plain text')[0], 400)

    def test_full_profile_archive_checks_origin_and_opens_only_a_restored_directory(self):
        self.server.open_profile = Mock()
        self.assertEqual(self.request('/api/profile/backup', {}, origin='https://outside.example')[0], 403)
        status, archive = self.request('/api/profile/backup', {})
        self.assertEqual(status, 200)
        with ZipFile(BytesIO(archive)) as bundle:
            self.assertIn('studio.sqlite3', bundle.namelist())
        self.assertEqual(self.request('/api/profile/restore', b'wrong format')[0], 400)
        status, restored = self.request('/api/profile/restore', archive)
        self.assertEqual(status, 200)
        self.assertTrue(restored['can_open'])
        self.assertEqual(self.request('/api/profile/open', {'profile': '../elsewhere'})[0], 400)
        self.server.open_profile.assert_not_called()
        status, opened = self.request('/api/profile/open', {'profile': restored['id']})
        self.assertEqual((status, opened['opened']), (200, True))
        self.assertEqual(str(self.server.open_profile.call_args.args[0]), restored['path'])

    def test_game_discovery_requires_origin_and_reviews_only_after_card_saved(self):
        url = 'https://provider.example/releases.rss'
        registration = {'url': url, 'developer': 'Public Developer'}
        self.assertEqual(self.request('/api/games/feed', registration, origin='https://bad.example')[0], 403)
        status, feed = self.request('/api/games/feed', registration)
        self.assertEqual(status, 200)
        self.assertEqual(self.request('/api/games/feed', registration)[0], 409)
        payload = b'<rss><channel><item><title>Orbiter</title><link>/orbiter</link></item></channel></rss>'
        with patch('game_discovery.fetch_resource', return_value=(payload, url, 'utf-8')) as fetch:
            self.assertEqual(self.request('/api/games/scan', {'feed': feed['id']})[1]['added'], 1)
            fetch.assert_called_once()
        inbox = self.request('/api/games/discover')[1]
        candidate = inbox['items'][0]
        self.assertEqual((inbox['new'], candidate['name']), (1, 'Orbiter'))
        card = {'name': candidate['name'], 'discovery': candidate['id'], 'watched': True}
        self.assertEqual(self.request('/api/games/save', dict(card, released_on='2020-01-01'))[0], 400)
        self.assertEqual(self.request('/api/games/discover')[1]['new'], 1)
        status, saved = self.request('/api/games/save', card)
        self.assertEqual(status, 200)
        self.assertEqual(self.request('/api/games/discover?scope=all')[1]['items'][0]['game'], saved['id'])
        self.assertEqual(self.request('/api/games/save', dict(card, name='Unwanted duplicate'))[0], 409)
        self.assertEqual(self.request('/api/games?scope=watched')[1]['total'], 1)


if __name__ == '__main__':
    unittest.main()
