from csv import DictReader
from io import StringIO
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import make_server
from backup import read_backup
import bulk_styles
from link_manager import apply_library, change_history, library, library_csv, plan, tagged_destination
from pages import change_page
from presets import block, project
from render import render
from storage import Conflict


class LinkLibraryTests(TestCase):
    def setUp(self):
        self.store = self.enterContext(make_server(self.enterContext(TemporaryDirectory()))).store
        self.first = self.create('=Travel', 'Guide')
        self.second = self.create('Weekend', 'Route')
        self.options = dict(url='https://visit.example/see?place=lake&utm_source=old#map',
                            tags={'utm_source': 'guide', 'utm_campaign': 'Day trip'},
                            selected=self.select('walk.example'))

    def create(self, name, label, archived=False):
        site = project(name, '', '#123456', '#123456', [
            block('hero', name, button=label, url='https://walk.example/'),
            block('links', 'Links', 'Home|index.html\nExtra|https://stay.example/'),
            block('footer', 'Foot')])
        site['organization'] = {'archived': archived}
        return self.store.create(site)

    def select(self, query, **options):
        with self.store.connect() as db:
            rows = library(db, dict(query=query, **options))['items']
        return [dict(row, previous=row['url']) for row in rows]

    def test_filters_archives_and_csv_include_only_matched_projects(self):
        self.create('Third', '=Formula', True)
        self.assertEqual(len(self.select('walk.example')), 2)
        rows = self.select('walk.example', archived=True)
        self.assertEqual(len(rows), 3)
        with self.assertRaisesRegex(ValueError, 'Архив'):
            plan(self.store, dict(self.options, selected=rows))
        self.assertEqual(len(self.select('weekend', scope='local')), 1)
        self.assertEqual(len(self.select('weekend', scope='external')), 2)
        with self.store.connect() as db:
            data = library_csv(db, dict(query='walk.example', archived=True))
            rows = list(DictReader(StringIO(data.decode('utf-8-sig'))))
            self.assertEqual(len(rows), 3)
            self.assertIn("'=Travel", {row['Проект'] for row in rows})
            self.assertIn("'=Formula", {row['Текст ссылки'] for row in rows})
            for opts in [dict(query=[]), dict(scope='bad'), dict(offset=True), dict(archived='false')]:
                with self.assertRaises(ValueError):
                    library(db, opts)

    def test_review_utm_history_disclosure_and_downloadable_backup(self):
        options = dict(self.options, partner=True, notice='Partner placement <original>')
        preview, _ = plan(self.store, options)
        self.assertEqual(preview['url'], 'https://visit.example/see?place=lake&utm_source=guide&utm_campaign=Day+trip#map')
        self.assertEqual(len(preview['projects']), 2)
        self.assertEqual(self.store.get(self.first['id']), self.first)
        for override in (dict(confirmed=1), dict(url='https://different.example/'), dict(notice='changed')):
            request = dict(options, plan=preview['plan'], confirmed=True)
            with self.assertRaises(ValueError):
                apply_library(self.store, {**request, **override})
        result = apply_library(self.store, dict(options, plan=preview['plan'], confirmed=True))
        self.assertEqual(len(self.select('visit.example', scope='utm')), 2)
        for original in [self.first, self.second]:
            current = self.store.get(original['id'])
            self.assertEqual(current['revision'], original['revision'] + 1)
            self.assertEqual(current['blocks'][-2]['kind'], 'affiliate_disclosure')
            self.assertEqual(current['blocks'][1], original['blocks'][1])
            html, _ = render(current, self.store.assets)
            self.assertIn('Partner placement &lt;original&gt;', html)
            with self.store.connect() as db:
                row, = change_history(db, current['id'])['items']
                self.assertEqual(row['before'][1], 'https://walk.example/')
                self.assertEqual(row['after'][1], preview['url'])
                entry = next(r for r in result['backups'] if r['name'] == current['name'])
                snapshot, _, _ = read_backup(bulk_styles.read_backup(db, entry['id']))
                self.assertEqual(snapshot['blocks'], original['blocks'])
        with self.assertRaises(Conflict):
            apply_library(self.store, dict(options, plan=preview['plan'], confirmed=True))

    def test_stale_second_project_rolls_back_entire_commit_and_backups(self):
        preview, _ = plan(self.store, self.options)
        previous = bulk_styles.commit

        def concurrent_save(store, pairs, action):
            site = pairs[1][0]
            store.save(site['id'], dict(site, title='Another window'), site['revision'])
            return previous(store, pairs, action)

        with patch('bulk_styles.commit', side_effect=concurrent_save), self.assertRaises(Conflict):
            apply_library(self.store, dict(self.options, plan=preview['plan'], confirmed=True))
        self.assertEqual(self.store.get(self.first['id']), self.first)
        self.assertEqual(self.store.get(self.second['id'])['title'], 'Another window')
        with self.store.connect() as db:
            self.assertEqual(bulk_styles.backups(db, 0)['total'], 0)
            self.assertEqual(change_history(db, self.first['id'])['total'], 0)

    def test_disclosure_once_per_page_for_multiple_locations(self):
        updated = change_page(self.store, dict(id=self.second['id'], revision=1, action='duplicate',
                                               slug='route', name='Second'))
        request = dict(self.options, partner=True, notice='Partner', selected=self.select('weekend', scope='external'))
        preview, _ = plan(self.store, request)
        self.assertEqual(preview['projects'][0]['disclosures'], ['index.html', 'route.html'])
        apply_library(self.store, dict(request, confirmed=True, plan=preview['plan']))
        current = self.store.get(updated['id'])
        for part in [current, *current['pages']]:
            self.assertEqual(sum(item['kind'] == 'affiliate_disclosure' for item in part['blocks']), 1)
        request.update(url='https://changed.example/', selected=self.select('visit.example'))
        preview, _ = plan(self.store, request)
        self.assertEqual(preview['projects'][0]['disclosures'], [])
        restored = self.store.restore(current['id'], updated['revision'], current['revision'])
        self.assertEqual(restored['blocks'], updated['blocks'])
        with self.store.connect() as db:
            self.assertEqual(change_history(db, current['id'])['items'][0]['revision'], restored['revision'])

    def test_bad_destinations_and_selections_rejected(self):
        for changes in (dict(url='javascript:alert(0)'), dict(url='file:///tmp/a'), dict(tags={'other': 'x'}),
                        dict(tags={'utm_term': 4}), dict(url='index.html'), dict(partner=True),
                        dict(selected=[]), dict(selected=self.options['selected']*2),
                        dict(selected=[dict(self.options['selected'][0], previous='stale')])):
            with self.assertRaises(ValueError):
                plan(self.store, {**self.options, **changes})
        self.assertEqual(tagged_destination('https://a.example/?a=2%20b&UTM_MEDIUM=mail&x=1#here',
                                            {'utm_medium': 'новая'}).split('utm_medium=')[0],
                         'https://a.example/?a=2%20b&x=1&')
        self.assertEqual(self.store.get(self.first['id']), self.first)

    def test_history_and_catalog_pagination(self):
        body = '\n'.join(f'{i}|https://list.example/{i}' for i in range(50))
        site = self.store.create(project('Long', '', '#111111', '#ffffff', [block('links', 'List', body)]))
        with self.store.connect() as db:
            first = library(db, dict(query='list.example'))
            second = library(db, dict(query='list.example', offset=40))
            self.assertEqual((first['total'], len(first['items']), len(second['items'])), (50, 40, 10))
            self.assertEqual(len(library_csv(db, dict(query='list.example', offset=40)).splitlines()), 51)
        site['blocks'][0]['body'] = ''
        self.store.save(site['id'], site, 1)
        with self.store.connect() as db:
            self.assertEqual(change_history(db, site['id'])['total'], 50)
            self.assertEqual(len(change_history(db, site['id'], 40)['items']), 10)
