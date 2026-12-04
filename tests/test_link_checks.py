from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from app import make_server
import link_checks
from pages import change_page
from presets import block, project
from storage import Conflict


def draft(name, body, image=''):
    blocks = [block('hero', name, image=image), block('text', 'Details', 'A section.'),
              block('links', 'Sources', body)]
    return project(name, '', '#101827', '#ffffff', blocks)


def selection(*projects):
    return [{key: project[key] for key in ('id', 'revision')} for project in projects]


class LinkCheckTests(TestCase):
    def test_broken_authored_destinations_and_media_are_saved_without_network(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as app:
            missing = 'a' * 64 + '.webp'
            first = app.store.create(draft('First', 'Anchor|#missing\nPage|lost.html\nPublic|https://example.org/', missing))
            second = app.store.create(draft('Second', 'Other|https://example.net/'))
            first = change_page(app.store, {'id': first['id'], 'revision': first['revision'],
                'action': 'create', 'slug': 'guide', 'name': 'Guide'})
            with patch('link_checks.public_status') as network:
                result = link_checks.run(app.store, {'projects': selection(first)})
                network.assert_not_called()
            report, = result['projects']
            self.assertEqual(report['counts']['broken'], 3)
            self.assertEqual(report['counts']['skipped'], 1)
            self.assertEqual({row['target'] for row in report['findings']}, {'#missing', 'lost.html', missing})
            self.assertEqual(report['pages'], 2)
            self.assertEqual(app.store.get(first['id']), first)
        with make_server(root) as app, app.store.connect() as db:
            self.assertEqual(link_checks.history(db, first['id']), [report])
            self.assertEqual(link_checks.history(db, second['id']), [])
            with patch('link_checks.public_status') as network, self.assertRaises(Conflict):
                link_checks.run(app.store, {'projects': [dict(id=first['id'], revision=1)], 'external': True})
            network.assert_not_called()

    def test_public_probe_reads_headers_and_follows_safe_redirects(self):
        responses = [Mock(status=302), Mock(status=404)]
        responses[0].getheader.return_value = '/missing'
        with patch('importer.resolve_public', return_value='1.1.1.1') as resolver:
            with patch('importer.HTTPConnection') as connection:
                connection.return_value.getresponse.side_effect = responses
                report = link_checks.public_status('http://example.org/page')
        self.assertEqual(report, {'status': 'broken', 'chain': [302, 404]})
        self.assertEqual(resolver.call_count, 2)
        self.assertEqual(connection.call_count, 2)
        for response in responses:
            response.read.assert_not_called()
            response.read1.assert_not_called()

    def test_redirect_to_private_address_is_not_requested(self):
        response = Mock(status=302)
        response.getheader.return_value = 'http://127.0.0.1/next'
        lookup = [[(2, 1, 6, '', ('1.1.1.1', 80))], [(2, 1, 6, '', ('127.0.0.1', 80))]]
        with patch('importer.socket.getaddrinfo', side_effect=lookup):
            with patch('importer.HTTPConnection') as connection:
                connection.return_value.getresponse.return_value = response
                report = link_checks.public_status('http://example.org/page')
        self.assertEqual(report['status'], 'unknown')
        self.assertEqual(report['chain'], [302])
        self.assertEqual(connection.call_count, 1)

    def test_external_targets_are_deduplicated_and_remaining_batch_continues(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as app:
            first = app.store.create(draft('First', 'A|https://example.org/gone#one\nB|https://example.org/gone#two'))
            second = app.store.create(draft('Second', 'A|https://example.org/gone\nB|https://example.org/live'))
            data = {'projects': selection(first, second), 'external': True}
            with patch('link_checks.NETWORK_BATCH', 1):
                with patch('link_checks.public_status', side_effect=[
                    {'status': 'broken', 'chain': [410]}, {'status': 'redirected', 'chain': [301, 200]},
                ]) as network:
                    initial = link_checks.run(app.store, data)
                    resumed = link_checks.run(app.store, dict(data, offset=initial['next_offset']))
            self.assertEqual([call.args[0] for call in network.call_args_list],
                             ['https://example.org/gone', 'https://example.org/live'])
            self.assertEqual((initial['external_count'], initial['external_checked'], initial['next_offset']), (2, 1, 1))
            self.assertEqual(initial['projects'][0]['counts']['broken'], 2)
            self.assertEqual(resumed['projects'][1]['counts']['redirected'], 1)
            self.assertIsNone(resumed['next_offset'])
