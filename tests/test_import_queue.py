from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

import import_queue
from app import make_server

HTML = b'<h1>Queued project</h1><p>Editable paragraph.</p>'
URL = 'https://example.org/site?selection=first'


class ImportQueueTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = directory.name
        self.server = make_server(self.root)
        self.addCleanup(self.server.server_close)
        self.store = self.server.store
        self.queue = self.server.import_queue
        self.stop = Event()

    def job(self, ident):
        with self.store.connect() as db:
            return import_queue.jobs(db, [ident])[0]

    def test_batch_validation_failure_retry_and_project_creation_after_reopening(self):
        with self.assertRaises(ValueError):
            import_queue.enqueue_urls(self.store, {'urls': [URL, 'file:///page.html']})
        with self.store.connect() as db:
            self.assertEqual(import_queue.jobs(db), [])
        first, second = import_queue.enqueue_urls(self.store, {'urls': [URL, URL + '#header', 'https://example.net/']})
        self.assertEqual(first['label'], 'example.org/site')
        self.assertNotIn('options', first)
        with make_server(self.root) as reopened, patch('importer.load_page', side_effect=[
                ValueError('Сайт ответил HTTP 503.'), (HTML.decode(), 'https://example.net/', {}),
                (HTML.decode(), URL, {})]) as load:
            queue = reopened.import_queue
            self.assertTrue(queue.run_one(self.stop))
            self.assertEqual(self.job(first['id'])['message'], 'Сайт ответил HTTP 503.')
            self.assertEqual(self.job(first['id'])['state'], 'failed')
            import_queue.control(self.store, {'id': first['id'], 'action': 'retry'})
            self.assertTrue(queue.run_one(self.stop))
            self.assertTrue(queue.run_one(self.stop))
            self.assertFalse(queue.run_one(self.stop))
        self.assertEqual([call.args[0] for call in load.call_args_list], [URL, 'https://example.net/', URL])
        self.assertEqual(self.job(first['id'])['attempts'], 2)
        for queued in (first, second):
            finished = self.job(queued['id'])
            self.assertEqual(finished['state'], 'completed')
            self.assertGreater(finished['report']['blocks'], 0)
            self.assertEqual(self.store.get(finished['project'])['name'], 'Queued project')
        self.assertEqual(len(self.store.list()), 5)

    def test_pause_and_cancel_prevent_insert_and_keep_the_file_for_retry(self):
        entry, = import_queue.enqueue_file(self.store, 'C:\\users\\sample.html', HTML, {})
        ident = entry['id']
        self.assertEqual(entry['label'], 'sample.html')
        import_queue.control(self.store, {'id': ident, 'action': 'pause'})
        self.assertFalse(self.queue.run_one(self.stop))
        import_queue.control(self.store, {'id': ident, 'action': 'retry'})

        def cancel_after_conversion(*args, **kwargs):
            result = convert(*args, **kwargs)
            cancelling = import_queue.control(self.store, {'id': ident, 'action': 'cancel'})
            self.assertEqual(cancelling['state'], 'cancelling')
            self.assertIsNone(import_queue.ImportQueue(self.store).claim())
            return result

        convert = import_queue.importer.import_page
        with patch('importer.import_page', side_effect=cancel_after_conversion):
            self.queue.run_one(self.stop)
        self.assertEqual(self.job(ident)['state'], 'cancelled')
        self.assertEqual(len(self.store.list()), 3)
        import_queue.control(self.store, {'id': ident, 'action': 'retry'})
        self.queue.run_one(self.stop)
        self.assertEqual(self.job(ident)['state'], 'completed')
        self.assertEqual(len(self.store.list()), 4)
        with self.store.connect() as db:
            self.assertIsNone(db.execute('SELECT html FROM import_jobs WHERE id=?', (ident,)).fetchone()[0])

    def test_expired_worker_cannot_create_a_second_project(self):
        entry, = import_queue.enqueue_file(self.store, 'sample.html', HTML, {})
        ident = entry['id']
        job = self.queue.claim()
        result = self.queue.prepare(job, self.stop)
        replacement = import_queue.ImportQueue(self.store)
        self.assertIsNone(replacement.claim())
        with self.store.connect() as db:
            db.execute('UPDATE import_jobs SET lease=0 WHERE id=?', (ident,))
        self.assertIsNone(replacement.claim())
        self.assertEqual(self.job(ident)['state'], 'paused')
        import_queue.control(self.store, {'id': ident, 'action': 'retry'})
        replacement.run_one(self.stop)
        self.queue.finish(ident, self.stop, result=result)
        self.assertEqual(self.job(ident)['state'], 'completed')
        self.assertEqual(len(self.store.list()), 4)

    def test_project_and_queue_result_are_committed_together(self):
        entry, = import_queue.enqueue_file(self.store, 'sample.html', HTML, {})
        encode = import_queue.json.dumps

        def reject_report(value, **kwargs):
            if kwargs.get('ensure_ascii') is False and 'warnings' in value:
                raise ValueError('synthetic encoding failure')
            return encode(value, **kwargs)

        with patch('import_queue.json.dumps', side_effect=reject_report):
            self.queue.run_one(self.stop)
        self.assertEqual(self.job(entry['id'])['state'], 'failed')
        self.assertEqual(self.job(entry['id'])['message'], 'synthetic encoding failure')
        self.assertEqual(len(self.store.list()), 3)
