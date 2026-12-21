from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from app import make_server
import games
import profile_archive
import research
from storage import Store
from svg_media import canonical_svg


class ProfileArchiveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        server = self.enterContext(make_server(self.root / 'active'))
        self.store = server.store

    def test_portable_backup_restores_projects_media_research_and_history(self):
        project = self.store.get(self.store.list()[0]['id'])
        previous = project['revision']
        updated = self.store.save(project['id'], dict(project, name='Archive fixture'), previous)
        svg = canonical_svg(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="5" height="5"/></svg>')
        asset = sha256(svg).hexdigest() + '.svg'
        (self.store.assets / asset).write_bytes(svg)
        telegram_key = b'fixture-private-telegram-credential'
        schedule_key = b'fixture-private-publish-credential'
        with self.store.connect() as db:
            game = games.save(db, {'name': 'Snapshot test game', 'favorite': True})
            rows = research.read_csv(b'country,language,engine,query,source,date,volume\nGB,en,google,example,Local,2026-10-04,1')
            dataset = research.save_dataset(db, 'Archived research', rows)
            db.execute('UPDATE telegram_settings SET enabled=1,credential=?', (telegram_key,))
            db.execute('''INSERT INTO scheduled_publications
                (id,studio_id,revision,provider,due,target,fingerprint,pages,preflight,check_after_publish,state,credential)
                VALUES ('scheduled',?,?,'vercel',2500000000,'{}','',1,'{}',0,'waiting',?)''',
                       (updated['id'], updated['revision'], schedule_key))
        archive_path = self.root / 'archive.zip'
        profile_archive.write_archive(self.store.root, archive_path)
        with ZipFile(archive_path) as archive:
            contents = archive.read('studio.sqlite3')
            self.assertNotIn(telegram_key, contents)
            self.assertNotIn(schedule_key, contents)
            self.assertEqual(archive.read('assets/' + asset), svg)
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT credential FROM telegram_settings').fetchone()[0], telegram_key)
            self.assertEqual(db.execute('SELECT credential FROM scheduled_publications').fetchone()[0], schedule_key)
        restored = profile_archive.stage_restore(self.store.root, lambda stream: stream.write(archive_path.read_bytes()))
        self.assertEqual(profile_archive.restored_profile(self.store.root, restored.name), restored)
        with make_server(restored) as restored_server, restored_server.store.connect() as db:
            saved = restored_server.store.get(updated['id'])
            self.assertEqual(saved['name'], 'Archive fixture')
            self.assertEqual(restored_server.store.snapshot(saved['id'], previous)['name'], project['name'])
            self.assertEqual((restored_server.store.assets / asset).read_bytes(), svg)
            self.assertTrue(games.lookup(db, game['id'])['favorite'])
            self.assertEqual(research.get_dataset(db, dataset['id'])['rows'], rows)
            self.assertEqual(tuple(db.execute('SELECT enabled,credential FROM telegram_settings').fetchone()), (0, None))
            self.assertEqual(tuple(db.execute('SELECT state,credential FROM scheduled_publications').fetchone()),
                             ('needs_token', None))

    def test_invalid_zip_leaves_no_partial_profile_and_keeps_active_database(self):
        snapshot = self.root / 'snapshot.zip'
        profile_archive.write_archive(self.store.root, snapshot)
        paths = self.store.root / 'restored-profiles'
        with ZipFile(snapshot) as archive:
            original = archive.read('studio.sqlite3')

        for name, payload in [('assets/../outside.txt', b'path'), ('studio.sqlite3', b'broken')]:
            corrupted = BytesIO()
            expected = {'studio.sqlite3': sha256(original).hexdigest()}
            with ZipFile(corrupted, 'w') as archive:
                archive.writestr('studio.sqlite3', payload if name == 'studio.sqlite3' else original)
                if name != 'studio.sqlite3':
                    archive.writestr(name, payload)
                    expected[name] = sha256(payload).hexdigest()
                archive.writestr('profile.json', json.dumps({'format': profile_archive.FORMAT, 'version': 1, 'sha256': expected}))
            with self.subTest(name=name), self.assertRaises(ValueError):
                profile_archive.stage_restore(self.store.root, lambda stream: stream.write(corrupted.getvalue()))
            self.assertEqual(list(paths.iterdir()), [])
        self.assertEqual(len(self.store.list()), 3)
        with self.assertRaises(ValueError):
            profile_archive.restored_profile(self.store.root, '../active')

    def test_an_older_profile_without_provider_tables_can_be_archived_and_opened(self):
        old_profile = Store(self.root / 'older')
        archive_path = self.root / 'older.zip'
        profile_archive.write_archive(old_profile.root, archive_path)
        restored = profile_archive.stage_restore(self.store.root, lambda stream: stream.write(archive_path.read_bytes()))
        with make_server(restored) as server, server.store.connect() as db:
            self.assertEqual(server.store.list(), old_profile.list())
            self.assertEqual(db.execute('SELECT enabled FROM telegram_settings').fetchone()[0], 0)
