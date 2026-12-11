from base64 import b64encode
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import make_server
import serp_archive


FIELDS = dict(engine='google', geo='BR', language='pt-BR', device='mobile', query='Website tools',
              day='2026-10-12', source='Manual screenshot')


class SerpArchiveTests(TestCase):
    def test_persists_scoped_image_and_result_types(self):
        directory = self.enterContext(TemporaryDirectory())
        image = b'\x89PNG\r\n\x1a\nfixture'
        results = ('3 | https://example.org/guide | organic | Guide\n'
                   '1 | https://ad.example.com/ | ad\n'
                   '2 | https://example.org/tools | organic | Tools | release')
        with make_server(directory) as app, app.store.connect() as db:
            project, other, *_ = app.store.list()
            record = serp_archive.create(db, project['id'], dict(FIELDS, results=results,
                                        image=b64encode(image).decode()))
        with make_server(directory) as app, app.store.connect() as db:
            found, = serp_archive.listing(db, project['id'], 'WEBSITE', 0)['items']
            self.assertEqual(found, record)
            detail = serp_archive.detail(db, project['id'], found['id'])
            self.assertEqual(detail['organic_domains'], {'example.org': 2})
            self.assertEqual(detail['types']['ad'], 1)
            self.assertEqual([item['position'] for item in detail['results']], [1, 2, 3])
            self.assertEqual(detail['results'][1]['title'], 'Tools | release')
            self.assertEqual(serp_archive.screenshot(db, project['id'], found['id']), (image, 'image/png'))
            with self.assertRaises(KeyError):
                serp_archive.screenshot(db, other['id'], found['id'])

    def test_comparison_uses_only_the_same_capture_context_and_organic_positions(self):
        directory = self.enterContext(TemporaryDirectory())
        with make_server(directory) as app, app.store.connect() as db:
            project = app.store.list()[0]['id']
            serp_archive.create(db, project, dict(FIELDS, results=(
                '1 | https://site.example/ | organic\n2 | https://old.example/ | organic')))
            serp_archive.create(db, project, dict(FIELDS, geo='US', day='2026-10-13',
                                                 results='1 | https://unrelated.example/ | organic'))
            latest = serp_archive.create(db, project, dict(FIELDS, day='2026-10-14', results=(
                '1 | https://ad.example/ | ad\n2 | https://site.example/ | organic\n'
                '3 | https://new.example/ | organic')))
            report = serp_archive.detail(db, project, latest['id'])['comparison']
            self.assertEqual(report, {'day': FIELDS['day'], 'changes': [
                {'url': 'https://site.example/', 'before': 1, 'after': 2},
                {'url': 'https://new.example/', 'before': None, 'after': 3},
                {'url': 'https://old.example/', 'before': 2, 'after': None},
            ]})

    def test_rejects_bad_evidence_before_storing(self):
        directory = self.enterContext(TemporaryDirectory())
        with make_server(directory) as app, app.store.connect() as db:
            project = app.store.list()[0]['id']
            for overrides in ({'image': 'invalid'}, {'results': '1 | javascript:alert(1) | organic'},
                              {'results': '1 | https://example.org/ | organic\n1 | https://example.info/ | ad'},
                              {'day': '2026-02-30'}, {}):
                with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                    serp_archive.create(db, project, dict(FIELDS, **overrides))
            self.assertEqual(serp_archive.listing(db, project, '', 0)['total'], 0)
