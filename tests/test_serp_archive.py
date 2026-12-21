from base64 import b64encode
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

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

    def test_comparison_and_pagination_use_insertion_order_when_timestamps_tie(self):
        directory = self.enterContext(TemporaryDirectory())
        with make_server(directory) as app, app.store.connect() as db:
            project = app.store.list()[0]['id']
            # Force UUID order to disagree with the order of successful inserts.
            identifiers = [UUID(int=n) for n in range(23, 0, -1)]
            with patch('serp_archive.uuid4', side_effect=identifiers):
                records = [serp_archive.create(db, project, dict(FIELDS,
                    results=f'{n} | https://site.example/ | organic')) for n in range(1, 24)]
            db.execute('UPDATE serp_archive SET created=? WHERE project=?',
                       ('2026-10-12T12:00:00+00:00', project))
        with make_server(directory) as app, app.store.connect() as db:
            first = serp_archive.listing(db, project, '', 0)['items']
            second = serp_archive.listing(db, project, '', len(first))['items']
            self.assertEqual([item['id'] for item in first + second], [item['id'] for item in reversed(records)])
            self.assertIsNone(serp_archive.detail(db, project, records[0]['id'])['comparison'])
            selected = records[10]['id']
            previous = serp_archive.detail(db, project, selected)['comparison']
            self.assertEqual(previous['changes'], [dict(url='https://site.example/', before=10, after=11)])
            report = serp_archive.period(db, project, selected, FIELDS['day'])
            self.assertEqual((report['count'], report['days']), (11, 1))
            self.assertEqual((report['rows'][0]['before'], report['rows'][0]['after']), (1, 11))
