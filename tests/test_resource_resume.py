from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

from app import make_server
import link_checks
from presets import project, block
from resource_integrity import ResourceCheck, verify_format
from storage import Conflict


class ResourceResumeTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.store = self.enterContext(make_server(self.root)).store
        names = []
        sizes = []
        for color in ('red', 'green', 'blue'):
            output = BytesIO()
            Image.new('RGB', (16, 16), color).save(output, format='PNG')
            raw = output.getvalue()
            name = sha256(raw).hexdigest() + '.png'
            (self.store.assets / name).write_bytes(raw)
            names.append(name)
            sizes.append(len(raw))
        self.names = sorted(names)
        self.enterContext(patch('resource_integrity.BATCH_LIMIT', max(sizes)))
        self.site = self.store.create(project('Report', '', '#123456', '#078653', [
            block('hero', 'A', button='Source', url='https://source.example/'),
            *[block('image', image=name) for name in names]]))
        self.selection = [dict(id=self.site['id'], revision=1)]

    def test_restart_consumes_each_file_once_and_preserves_external_result(self):
        with patch('link_checks.public_status', return_value=dict(status='broken', chain=[404])) as network, \
                patch('resource_integrity.verify_format', wraps=verify_format) as verify:
            first = link_checks.run(self.store, dict(projects=self.selection, external=True))
            self.assertEqual(first['projects'][0]['resources']['remaining'], 2)
            with make_server(self.root) as server:
                with server.store.connect() as db:
                    report, = link_checks.history(db, self.site['id'])
                token = report['resources']['resume']
                second = link_checks.run(server.store, dict(projects=self.selection, resume=token))
                with self.assertRaises(Conflict):
                    link_checks.run(server.store, dict(projects=self.selection, resume=token))
                last = link_checks.run(server.store, dict(projects=self.selection, resume=second['resume']))
                self.assertIsNone(last['resume'])
                report, = last['projects']
                self.assertEqual(report['counts']['broken'], 1)
                self.assertEqual(report['findings'][0]['chain'], [404])
                self.assertEqual(report['resources']['remaining'], 0)
                with server.store.connect() as db:
                    self.assertTrue(all(r['resources']['resume'] is None
                                        for r in link_checks.history(db, self.site['id'])))
            network.assert_called_once()
            self.assertEqual([call.args[0] for call in verify.call_args_list], self.names)

    def test_invalidated_on_file_change_project_revision_or_selection_change(self):
        initial = link_checks.run(self.store, dict(projects=self.selection))
        token = initial['resume']
        second = self.store.create(self.site)
        for choice in ([dict(id=second['id'], revision=1)], self.selection + [dict(id=second['id'], revision=1)]):
            with self.assertRaises(Conflict):
                link_checks.run(self.store, dict(projects=choice, resume=token))
        (self.store.assets / self.names[0]).write_bytes(b'changed')
        with self.assertRaises(Conflict):
            link_checks.run(self.store, dict(projects=self.selection, resume=token))
        token = link_checks.run(self.store, dict(projects=self.selection))['resume']
        self.store.save(self.site['id'], dict(self.site, name='Different'), 1)
        for revision in (1, 2):
            with self.assertRaises(Conflict):
                link_checks.run(self.store, dict(projects=[dict(id=self.site['id'], revision=revision)], resume=token))

    def test_no_network_on_resume_shared_targets_and_expiration(self):
        second = self.store.create(self.site)
        self.selection.append(dict(id=second['id'], revision=1))
        with patch('link_checks.public_status') as network:
            initial = link_checks.run(self.store, dict(projects=self.selection))
            token = initial['resume']
            self.assertEqual([r['resources']['total'] for r in initial['projects']], [3, 3])
            for request in [dict(resume=True), dict(resume='bad'), dict(resume=token, external=True)]:
                with self.assertRaises(ValueError):
                    link_checks.run(self.store, dict(projects=self.selection, **request))
            with self.store.connect() as db:
                db.execute("UPDATE link_check_sessions SET created='2000-01-01'")
            with self.assertRaises(Conflict):
                link_checks.run(self.store, dict(projects=self.selection, resume=token))
            network.assert_not_called()

    def test_changes_during_inspection_do_not_commit_a_stale_report(self):
        def change(_):
            self.store.save(self.site['id'], dict(self.site, name='Changed'), 1)
            return dict(status='ok', chain=[200])
        with patch('link_checks.public_status', side_effect=change), self.assertRaises(Conflict):
            link_checks.run(self.store, dict(projects=self.selection, external=True))
        with self.store.connect() as db:
            self.assertEqual(link_checks.history(db, self.site['id']), [])
            self.assertEqual(db.execute('SELECT count(*) FROM link_check_sessions').fetchone()[0], 0)

    def test_mp4_boxes_reject_truncation_audio_and_absent_payload(self):
        clip = (Path(__file__).parent / 'fixtures' / 'background-sample.mp4').read_bytes()
        verify_format('sample.mp4', clip)
        verify_format('sample.mp4', clip + b'\0\0\0\1free' + (16).to_bytes(8, 'big'))
        verify_format('sample.mp4', clip + b'\0\0\0\0free')
        for bad in [clip[:-1], clip[:16], clip.replace(b'vide', b'soun'), clip.replace(b'mdat', b'free'),
                    clip.replace(b'moov', b'free'), clip + b'\0\0\0\1free', clip + b'\0\0\0\2free']:
            with self.assertRaises(ValueError):
                verify_format('sample.mp4', bad)
        with self.assertRaises(OverflowError):
            verify_format('sample.mp4', clip + b'\0\0\0\x08free' * 20001)
        raw = clip[:16]
        name = sha256(raw).hexdigest() + '.mp4'
        (self.store.assets / name).write_bytes(raw)
        result = ResourceCheck(self.store.assets).check(name)
        self.assertEqual((result['status'], result['problem']), ('broken', 'format'))
