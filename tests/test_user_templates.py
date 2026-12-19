from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from sqlite3 import connect
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from unittest import TestCase

from app import make_server
from presets import presets
import user_templates

class UserTemplateTests(TestCase):
    def test_snapshot_persists_and_new_site_has_independent_identity(self):
        directory = self.enterContext(TemporaryDirectory())
        with make_server(directory) as server, server.store.connect() as db:
            store = server.store
            original = store.get(store.list()[0]['id'])
            original['base'] = 'https://example.org/'
            template = user_templates.save(db, original, 'Example')
        with make_server(directory) as server, server.store.connect() as db:
            self.assertEqual(user_templates.listing(db), [template])
            snapshot = user_templates.read(db, template['id'], 'Another Site')
        created = server.store.create(snapshot)
        self.assertEqual(created['blocks'], original['blocks'])
        self.assertNotEqual(created['id'], original['id'])
        self.assertEqual(created['name'], 'Another Site')
        self.assertEqual(created['base'], '')


    def test_library_round_trip_with_media_and_atomic_rejection(self):
        original_directory = self.enterContext(TemporaryDirectory())
        target_directory = self.enterContext(TemporaryDirectory())
        with make_server(original_directory) as source, source.store.connect() as db:
            project = source.store.get(source.store.list()[0]['id'])
            image = b'\x89PNG\r\n\x1a\nfixture'
            filename = sha256(image).hexdigest() + '.png'
            (source.store.assets / filename).write_bytes(image)
            project['blocks'][1]['image'] = filename
            first = user_templates.save(db, project, 'Source', {
                'category': 'SEO', 'tags': ['Guide', ' guide ', 'News'], 'favorite': True,
            })
            user_templates.duplicate(db, first['id'], 'Copy')
            payload = user_templates.export_library(db, source.store.assets)

        broken = BytesIO()
        with ZipFile(BytesIO(payload)) as source, ZipFile(broken, 'w') as output:
            for name in source.namelist():
                output.writestr(name, b'invalid archive' if name == '1.zip' else source.read(name))
        with make_server(target_directory) as target:
            with self.assertRaisesRegex(ValueError, 'ZIP'):
                user_templates.import_library(broken.getvalue(), target.store)
            self.assertFalse((target.store.assets / filename).exists())
            self.assertEqual(user_templates.import_library(payload, target.store), 2)
            with target.store.connect() as db:
                rows = user_templates.listing(db)
                self.assertEqual([row['name'] for row in rows], ['Copy', 'Source'])
                self.assertEqual(rows[1]['category'], 'SEO')
                self.assertEqual(rows[1]['tags'], ['Guide', 'News'])
                self.assertTrue(rows[1]['favorite'])
                self.assertNotEqual(rows[1]['id'], first['id'])
                self.assertEqual(user_templates.snapshot(db, rows[1]['id'])['blocks'][1]['image'], filename)
            self.assertEqual((target.store.assets / filename).read_bytes(), image)

    def test_existing_library_migrates_without_losing_snapshots(self):
        directory = self.enterContext(TemporaryDirectory())
        database = Path(directory) / 'studio.sqlite3'
        original = presets()[0]
        with closing(connect(database)) as db, db:
            db.execute('CREATE TABLE user_templates(id TEXT PRIMARY KEY, name TEXT NOT NULL, body TEXT NOT NULL)')
            db.execute('INSERT INTO user_templates VALUES (?,?,?)', ('legacy', 'Legacy', json.dumps(original)))
        with make_server(directory) as server, server.store.connect() as db:
            self.assertEqual(user_templates.listing(db), [
                {'id': 'legacy', 'name': 'Legacy', 'category': '', 'tags': [], 'favorite': False},
            ])
            user_templates.update(db, 'legacy', {'name': 'Updated', 'category': 'SEO', 'favorite': True})
            self.assertEqual(user_templates.snapshot(db, 'legacy'), original)
            self.assertTrue(user_templates.listing(db)[0]['favorite'])
