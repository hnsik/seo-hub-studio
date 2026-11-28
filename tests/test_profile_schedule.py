from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
import unittest
from unittest.mock import patch

from app import make_server
import profile_archive
import profile_schedule
from storage import Conflict


class ProfileScheduleTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.server = self.enterContext(make_server(self.root))
        self.now = 1_795_852_800
        self.scheduler = profile_schedule.Scheduler(self.server.store, Lock(), clock=lambda: self.now)

    def configure(self, interval=1, keep=3):
        revision = self.scheduler.status()['settings']['revision']
        return self.scheduler.configure(dict(interval_days=interval, keep=keep, revision=revision))

    def test_schedule_creates_restorable_copies_and_rotates_only_managed_files(self):
        self.assertFalse(self.scheduler.check_due())
        self.assertEqual(self.configure()['settings']['next_at'], self.now)
        self.assertTrue(self.scheduler.check_due())
        directory = profile_schedule.library(self.root)
        (directory / 'unrelated.zip').write_bytes(b'keep')
        first = self.scheduler.status()['copies'][0]['name']
        for _ in range(3):
            self.assertFalse(self.scheduler.check_due())
            self.now += profile_schedule.DAY
            self.assertTrue(self.scheduler.check_due())
        report = self.scheduler.status()
        self.assertEqual(len(report['copies']), 3)
        self.assertFalse((directory / first).exists())
        self.assertEqual((directory / 'unrelated.zip').read_bytes(), b'keep')
        self.assertEqual(report['settings']['next_at'], self.now + profile_schedule.DAY)
        name = report['copies'][0]['name']
        restored = profile_archive.restore_archive(self.root, profile_schedule.backup_path(self.root, name))
        with make_server(restored) as copy:
            self.assertEqual(copy.store.list(), self.server.store.list())
            restored_schedule = copy.profile_scheduler.status()
            self.assertEqual(restored_schedule['copies'], [])
            self.assertEqual(restored_schedule['settings']['interval_days'], 1)
            self.assertFalse(restored_schedule['settings']['running'])

    def test_retry_keeps_previous_archive_and_releases_lease(self):
        self.configure(7)
        self.assertTrue(self.scheduler.check_due())
        first = self.scheduler.status()['copies']
        self.now += 7 * profile_schedule.DAY
        with patch('profile_archive.write_archive', side_effect=OSError('full volume')):
            self.assertTrue(self.scheduler.check_due())
        result = self.scheduler.status()
        self.assertEqual(result['copies'], first)
        self.assertIn('свободное место', result['settings']['last_error'])
        self.assertEqual(result['settings']['next_at'], self.now + profile_schedule.RETRY)
        self.assertFalse(result['settings']['running'])
        self.now += profile_schedule.RETRY
        self.assertTrue(self.scheduler.check_due())
        self.assertEqual(self.scheduler.status()['settings']['last_error'], '')

    def test_concurrent_worker_and_disabled_schedule_cannot_publish_another_copy(self):
        original = profile_archive.write_archive
        competing = profile_schedule.Scheduler(self.server.store, Lock(), clock=lambda: self.now)
        self.configure()

        def snapshot(root, destination):
            self.assertTrue(competing.status()['settings']['running'])
            self.assertFalse(competing.check_due())
            self.configure(0)
            original(root, destination)

        with patch('profile_archive.write_archive', side_effect=snapshot):
            self.assertTrue(self.scheduler.check_due())
        result = self.scheduler.status()
        self.assertEqual(result['copies'], [])
        self.assertIsNone(result['settings']['next_at'])
        with self.assertRaises(Conflict):
            self.scheduler.configure(dict(interval_days=7, keep=3, revision=0))
