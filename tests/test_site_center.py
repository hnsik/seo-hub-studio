from io import BytesIO
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import analytics
from app import make_server
import finance
import publishing
import site_center
from storage import Conflict


class SiteCenterTests(TestCase):
    def test_selected_metadata_publication_and_observed_metrics(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as app:
            store = app.store
            ident = store.list()[0]['id']
            before = store.get(ident)
            saved = site_center.organize(store, {'id': ident, 'revision': before['revision'],
                'organization': {'folder': 'Guides', 'group': 'Editorial', 'geo': 'br',
                                 'tags': ['Starter'], 'favorite': True}})
            self.assertEqual(saved['organization']['geo'], 'BR')
            with self.assertRaises(Conflict):
                site_center.organize(store, {'id': ident, 'revision': before['revision'], 'organization': {}})
            with store.connect() as db:
                publishing.record(db, saved, {'id': 'dpl_test', 'status': 'READY', 'url': 'https://example.org/',
                                  'mode': 'production'}, 'selected-project', '')
                analytics.save_report(db, ident, {
                    'provider': 'google', 'dimension': 'date', 'rows': [
                        {'key': '2026-11-01', 'clicks': 10}, {'key': '2026-11-02', 'clicks': 7},
                    ],
                })
                finance.record(db, ident, {'day': '2026-11-01', 'currency': 'USD', 'kind': 'cost',
                                            'category': 'hosting', 'amount': '12.35'})
                data = site_center.listing(db, store.assets, {'visibility': 'favorites', 'geo': 'BR',
                    'query': 'Starter', 'status': 'published', 'month': '2026-11'})
            row, = data['projects']
            self.assertEqual((row['hosting'], row['status']), ('Vercel', 'published'))
            self.assertEqual(row['search']['clicks'], 17)
            self.assertEqual(row['finance'][0]['costs'], 1235)
            self.assertEqual(data['summary']['published'], 1)

    def test_archive_filters_and_batch_selection(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as app:
            store = app.store
            first, second, *_ = store.list()
            archived = site_center.organize(store, {'id': first['id'], 'revision': first['revision'],
                                                    'organization': {'archived': True}})
            with store.connect() as db:
                archived_rows = site_center.listing(db, store.assets, {'visibility': 'archived'})['projects']
                self.assertEqual([row['id'] for row in archived_rows], [first['id']])
                self.assertEqual(site_center.listing(db, store.assets, {})['total'], 2)
            selected = [{key: second[key] for key in ('id', 'revision')}]
            audits = site_center.audit_batch(store, selected)
            self.assertEqual([row['name'] for row in audits], [second['name']])
            with ZipFile(BytesIO(site_center.export_batch(store, selected))) as bundle:
                folders = {filename.split('/')[0] for filename in bundle.namelist()}
                folder, = folders
                self.assertTrue(folder.endswith(second['id'][:12]))
                self.assertIn(second['name'].encode(), bundle.read(folder + '/index.html'))
            self.assertEqual(store.get(first['id']), archived)
            self.assertEqual(store.get(second['id'])['revision'], second['revision'])
