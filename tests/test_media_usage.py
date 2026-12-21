import csv
from hashlib import sha256
from io import StringIO
from tempfile import TemporaryDirectory
from unittest import TestCase

import media_library
from presets import block, project
from render import WEB, media_names
from storage import Store


class MediaUsageTests(TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(TemporaryDirectory()))
        self.db = self.enterContext(self.store.connect())
        media_library.create_tables(self.db)
        raw = (WEB / 'assets' / 'avia.webp').read_bytes()
        self.name = sha256(raw).hexdigest() + '.webp'
        (self.store.assets / self.name).write_bytes(raw)
        self.other = 'a' * 64 + '.png'
        self.site = project('=danger', '', '#234567', '#567890', [
            block('hero', 'Heading', image=self.name), block('image', image=self.name)])
        self.site['pages'] = [dict(slug='news', name='News', lang='en', social_image=self.other,
                                   blocks=[block('gallery', body=f'{self.name}|ALT')])]
        self.saved = self.store.create(self.site)

    def listing(self, scope):
        result = media_library.catalog(self.db, self.saved, self.store.assets, scope=scope)
        return {row['filename'] for row in result['items']}

    def test_distinguishes_repeated_use_in_one_project_from_archived_copy(self):
        self.assertEqual(self.listing('exclusive'), {self.name, self.other})
        self.assertEqual(self.listing('shared'), set())
        self.assertEqual(self.listing('missing'), {self.other})
        second = self.store.create(dict(self.site, name='Saved copy', pages=[], organization={'archived': True}))
        self.assertEqual(self.listing('shared'), {self.name})
        self.assertEqual(self.listing('exclusive'), {self.other})
        report = media_library.usage(self.db, self.name, 0)
        self.assertEqual(report['total'], 2)
        self.assertTrue(next(item for item in report['items'] if item['id'] == second['id'])['archived'])
        self.assertEqual(report['items'][0]['places'], ['index.html · блок 1', 'index.html · блок 2', 'news.html · блок 1'])

    def test_revision_history_is_not_a_live_reference_and_is_never_deleted(self):
        self.saved = self.store.save(self.saved['id'], dict(self.saved, blocks=[], pages=[]), self.saved['revision'])
        self.assertIn(self.name, self.listing('unused'))
        self.assertEqual(media_library.usage(self.db, self.name, 0)['total'], 0)
        self.assertTrue((self.store.assets / self.name).is_file())
        self.assertEqual(self.db.execute('SELECT count(*) FROM history WHERE project=?', (self.saved['id'],)).fetchone()[0], 1)

    def test_paged_usage_is_stable_and_paths_are_rejected(self):
        for i in range(25):
            self.store.create(dict(self.site, name=f'Copy {i}'))
        first = media_library.usage(self.db, self.name, 0)
        last = media_library.usage(self.db, self.name, first['next_offset'])
        self.assertEqual(len({row['id'] for row in first['items'] + last['items']}), 26)
        self.assertIsNone(last['next_offset'])
        for name, offset in [('../' + self.name, 0), (self.name, -1), ('', 1)]:
            with self.assertRaises(ValueError):
                media_library.usage(self.db, name, offset)

    def test_csv_preserves_metadata_limits_scope_and_neutralizes_formulas(self):
        media_library.update(self.db, dict(filename=self.name, title='@danger', source='-caption',
                                           rights='Photo, original\nAuthor'), self.store.assets)
        payload = media_library.project_csv(self.db, self.saved, self.store.assets)
        rows = {row['Файл']: row for row in csv.DictReader(StringIO(payload.decode('utf-8-sig')))}
        self.assertEqual(rows.keys(), media_names(self.saved))
        row = rows[self.name]
        self.assertEqual((row['Проект'], row['Название'], row['Источник']), ("'=danger", "'@danger", "'-caption"))
        self.assertEqual(row['Права'], 'Photo, original\nAuthor')
        self.assertEqual(row['Используется в проектах'], '1')
        self.assertEqual(rows[self.other]['Размер в байтах'], 'Отсутствует')
        self.assertIn('news.html', row['Расположение в этом проекте'])
