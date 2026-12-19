from io import BytesIO
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import activity
from app import make_server
from backup import make_backup
import bulk_styles
from storage import Conflict, Store


class ActivityAndStylesTests(TestCase):
    def test_journal_migrates_existing_revisions_and_keeps_comments(self):
        root = self.enterContext(TemporaryDirectory())
        store = Store(root)
        project = store.get(store.list()[0]['id'])
        saved = store.save(project['id'], dict(project, title='Updated'), project['revision'])
        with store.connect() as db:
            db.execute('DROP TABLE project_activity')
            db.execute('DELETE FROM initialized WHERE flag=2')
        store = Store(root)
        with store.connect() as db:
            events = activity.listing(db, project['id'], 0)
            self.assertEqual([row['revision'] for row in events['entries']], [2, 1])
            notes = activity.comment(db, project['id'], 1, 'Original framing')
            self.assertEqual(notes[0]['text'], 'Original framing')
        restored = store.restore(project['id'], 1, saved['revision'])
        with store.connect() as db:
            self.assertEqual(activity.listing(db, project['id'], 0)['entries'][0]['action'], 'restored')
            self.assertEqual(activity.revision_info(db, project['id'], 1)[0]['text'], 'Original framing')
            self.assertEqual(restored['revision'], 3)

    def test_preview_and_backups_respect_project_selection(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as app:
            store = app.store
            first, second, untouched = [store.get(row['id']) for row in store.list()]
            selected = [{key: item[key] for key in ('id', 'revision')} for item in (first, second)]
            changes = {'projects': selected, 'styles': {'accent': '#112233'}}
            self.assertEqual(len(bulk_styles.preview(store, changes)), 2)
            self.assertEqual(store.get(first['id']), first)
            records = bulk_styles.apply(store, changes)
            self.assertEqual(len(records), 2)
            self.assertEqual(store.get(untouched['id']), untouched)
            self.assertEqual(store.get(first['id'])['accent'], '#112233')
            with store.connect() as db:
                payload = bulk_styles.read_backup(db, records[0]['id'])
                self.assertEqual(activity.listing(db, first['id'], 0)['entries'][0]['action'], 'styles_changed')
            with ZipFile(BytesIO(payload)) as archive:
                original = json.loads(archive.read('project.json'))['project']
                self.assertEqual(original['accent'], first['accent'])

    def test_batch_conflict_during_backup_leaves_no_partial_changes(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as app:
            store = app.store
            first, second, *_ = [store.get(row['id']) for row in store.list()]
            selected = [{key: item[key] for key in ('id', 'revision')} for item in (first, second)]

            def while_backing_up(project, directory):
                if project['id'] == second['id']:
                    store.save(second['id'], dict(second, title='Concurrent change'), second['revision'])
                return make_backup(project, directory)

            with patch('bulk_styles.make_backup', side_effect=while_backing_up), self.assertRaises(Conflict):
                bulk_styles.apply(store, {'projects': selected, 'styles': {'accent': '#112233'}})
            self.assertEqual(store.get(first['id']), first)
            self.assertEqual(store.get(second['id'])['accent'], second['accent'])
            with store.connect() as db:
                self.assertEqual(bulk_styles.backups(db, 0)['total'], 0)
                self.assertEqual(activity.listing(db, first['id'], 0)['total'], 1)
