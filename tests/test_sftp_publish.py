from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import json
from socket import socket
import stat
from tempfile import TemporaryDirectory
from threading import Event, Thread
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from app import make_server
import sftp_publish
from sftp_transport import connect, fingerprint
from site_center import publish_status
import site_migration
from storage import Conflict
from test_site_migration import migration_project

ROOT = '/srv/site'
URL = 'https://new.example.net/'
PIN = 'SHA256:' + 'a' * 43
AUTH = 'fixture-credential-only'
OPTIONS = dict(host='vps.example.org', port=22, user='test-deploy', root=ROOT, url=URL, fingerprint=PIN, password=AUTH)
CURRENT = ROOT + '/current'

try:
    import paramiko
except ImportError:
    paramiko = None


class Upload(BytesIO):
    def __init__(self, files, path):
        super().__init__()
        self.files, self.path = files, path

    def close(self):
        if not self.closed:
            self.files[self.path] = self.getvalue()
        super().close()


class MemorySftp:
    def __init__(self):
        self.dirs = {'/srv', ROOT, ROOT + '/releases', ROOT + '/releases/initial'}
        self.links = {CURRENT: 'releases/initial'}
        self.files = {ROOT + '/releases/initial/index.html': b'original version'}
        self.events = []
        self.corrupt = False
        self.disconnect = False

    @contextmanager
    def connect(self, target, authentication):
        if authentication != (AUTH, ''):
            raise AssertionError('Unexpected credentials')
        yield self

    def checkpoint(self):
        pass

    def normalize(self, path):
        return path

    def lstat(self, path):
        if path in self.dirs:
            return SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_size=0)
        if path in self.links:
            return SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_size=len(self.links[path]))
        if path in self.files:
            return SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_size=len(self.files[path]))
        raise FileNotFoundError(2, 'No such path')

    def readlink(self, path):
        return self.links[path]

    def mkdir(self, path, mode=0o777):
        if path in self.dirs:
            raise FileExistsError(17, 'Exists')
        if path.rsplit('/', 1)[0] not in self.dirs:
            raise FileNotFoundError(2, 'No parent directory')
        self.events.append(('mkdir', path))
        self.dirs.add(path)

    def open(self, path, mode):
        if mode == 'wx':
            if path in self.files or path in self.links or path in self.dirs:
                raise FileExistsError(17, 'Exists')
            if path.rsplit('/', 1)[0] not in self.dirs:
                raise FileNotFoundError(2, 'No parent directory')
            self.events.append(('write', path))
            self.files[path] = b''
            return Upload(self.files, path)
        if path not in self.files:
            raise FileNotFoundError(2, 'No such file')
        content = self.files[path]
        return BytesIO((b'!' + content[1:]) if self.corrupt and content else content)

    def remove(self, path):
        if path in self.links:
            del self.links[path]
        elif path in self.files:
            del self.files[path]
        else:
            raise FileNotFoundError(2, 'No such file')

    def rmdir(self, path):
        if any(name.startswith(path + '/') for name in self.dirs | self.files.keys() | self.links.keys()):
            raise OSError(39, 'Not empty')
        self.dirs.remove(path)

    def symlink(self, value, path):
        if path in self.links or path in self.files or path in self.dirs:
            raise FileExistsError(17, 'Exists')
        self.links[path] = value

    def posix_rename(self, old, new):
        self.events.append(('switch', new))
        self.links[new] = self.links.pop(old)
        if self.disconnect:
            raise EOFError()


class SftpPublishTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.server = self.enterContext(make_server(self.root))
        self.store = self.server.store
        self.project = self.store.create(migration_project())
        self.remote = MemorySftp()
        self.enterContext(patch('sftp_publish.connect', self.remote.connect))

    def plan(self, **options):
        return sftp_publish.prepare(self.store, self.project, dict(OPTIONS, revision=self.project['revision']) | options)

    def send(self, plan, **options):
        raw = dict(plan=plan['id'], confirm=plan['confirmation'], password=AUTH) | options
        return sftp_publish.publish(self.store, self.project, raw)

    def test_confirmed_release_and_rollback_leave_previous_files_and_no_credentials(self):
        plan = self.plan()
        self.assertEqual(self.remote.events, [])
        with self.assertRaises(ValueError):
            self.send(plan, confirm='different')
        result = self.send(plan)
        self.assertEqual(result['stage'], 'published')
        self.assertEqual(self.remote.links[CURRENT], plan['release'])
        for name, digest in plan['files'].items():
            payload = self.remote.files[ROOT + '/' + plan['release'] + '/' + name]
            self.assertEqual(sha256(payload).hexdigest(), digest)
        self.assertEqual(self.send(plan), result)
        self.assertEqual(self.remote.events.count(('switch', CURRENT)), 1)
        self.assertEqual(self.remote.files[ROOT + '/releases/initial/index.html'], b'original version')
        rollback = sftp_publish.prepare_rollback(self.store, self.project, dict(plan=plan['id'], password=AUTH))
        self.assertEqual(self.send(rollback)['stage'], 'published')
        self.assertEqual(self.remote.links[CURRENT], 'releases/initial')
        self.assertFalse(any('.studio-deploy-lock' in path for path in self.remote.dirs))
        with self.store.connect() as db:
            self.assertEqual(publish_status(db, self.project['id']), ('published', 'SFTP / VPS'))
            self.assertNotIn(AUTH, json.dumps([dict(row) for row in db.execute('SELECT * FROM sftp_publications')]))

    def test_corrupt_upload_or_changed_current_never_switches_working_website(self):
        plan = self.plan()
        self.remote.corrupt = True
        result = self.send(plan)
        self.assertEqual(result['stage'], 'failed')
        self.assertEqual(self.remote.links[CURRENT], 'releases/initial')
        self.assertNotIn(('switch', CURRENT), self.remote.events)
        another = self.plan()
        self.remote.dirs.add(ROOT + '/releases/unrelated')
        self.remote.links[CURRENT] = 'releases/unrelated'
        self.assertEqual(self.send(another)['stage'], 'conflict')
        self.assertEqual(self.remote.links[CURRENT], 'releases/unrelated')
        self.remote.links[CURRENT] = '../outside'
        with self.assertRaises(ValueError):
            self.plan()

    def test_reconcile_after_lost_switch_response_and_reopen_history(self):
        plan = self.plan()
        self.remote.disconnect = True
        self.assertEqual(self.send(plan)['stage'], 'unknown')
        self.assertEqual(self.send(plan)['stage'], 'unknown')
        self.assertEqual(self.remote.events.count(('switch', CURRENT)), 1)
        outcome = sftp_publish.reconcile(self.store, self.project['id'], dict(plan=plan['id'], password=AUTH))
        self.assertEqual((outcome['stage'], outcome['observed']), ('published', plan['release']))
        with make_server(self.root) as restarted, restarted.store.connect() as db:
            self.assertEqual(sftp_publish.history(db, self.project['id'])[0]['stage'], 'published')

    def test_rollback_refuses_to_activate_modified_managed_release(self):
        first = self.plan()
        self.send(first)
        self.project = self.store.save(self.project['id'], dict(self.project, title='Version 2'), self.project['revision'])
        second = self.plan()
        self.send(second)
        self.remote.files[ROOT + '/' + first['release'] + '/index.html'] = b'unexpected change'
        rollback = sftp_publish.prepare_rollback(self.store, self.project, dict(plan=second['id'], password=AUTH))
        self.assertEqual(self.send(rollback)['stage'], 'failed')
        self.assertEqual(self.remote.links[CURRENT], second['release'])

    def test_transfer_stages_only_files_of_matching_migration(self):
        package = site_migration.prepare(self.store, self.project, dict(revision=self.project['revision'], target=URL))
        plan = self.plan(migration=package['id'])
        self.assertEqual(self.send(plan)['stage'], 'published')
        paths = [name for name in self.remote.files if plan['release'] in name]
        self.assertFalse(any('backup/' in name or 'migration.json' in name for name in paths))
        self.assertIn(b'https://old.example.org/', self.remote.files[ROOT + '/' + plan['release'] + '/robots.txt'])
        with self.assertRaises(Conflict):
            self.plan(migration=package['id'], url='https://wrong.example.org/')


@skipUnless(paramiko, 'Requires optional SFTP dependency')
class SftpWireTests(TestCase):
    def test_host_key_verified_before_password_and_real_sftp_channel_opens(self):
        host_key = paramiko.RSAKey.generate(2048)
        passwords = []
        stop = Event()
        endpoint = self.enterContext(socket())
        endpoint.bind(('127.0.0.1', 0))
        endpoint.listen()
        endpoint.settimeout(0.2)

        class Server(paramiko.ServerInterface):
            def check_auth_password(self, user, secret):
                passwords.append((user, secret))
                return paramiko.AUTH_SUCCESSFUL

            def check_channel_request(self, kind, chanid):
                if kind == 'session':
                    return paramiko.OPEN_SUCCEEDED
                return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

        def serve():
            for _ in range(2):
                while not stop.is_set():
                    try:
                        incoming, _ = endpoint.accept()
                    except TimeoutError:
                        continue
                    except OSError:
                        return
                    break
                else:
                    return
                with paramiko.Transport(incoming) as transport:
                    transport.add_server_key(host_key)
                    transport.set_subsystem_handler('sftp', paramiko.SFTPServer, paramiko.SFTPServerInterface)
                    # A client with an untrusted host key can disconnect during the server handshake.
                    transport.start_server(event=Event(), server=Server())
                    while transport.is_active() and not stop.wait(0.01):
                        pass

        worker = Thread(target=serve, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 3)
        self.addCleanup(stop.set)
        target = dict(host='127.0.0.1', port=endpoint.getsockname()[1], user='fixture', fingerprint=PIN)
        with self.assertRaisesRegex(ValueError, 'Отпечаток'):
            with connect(target, (AUTH, '')):
                self.fail('Mismatched SSH key accepted')
        self.assertEqual(passwords, [])
        with connect(dict(target, fingerprint=fingerprint(host_key)), (AUTH, '')) as channel:
            self.assertEqual(channel.normalize('/'), '/')
        self.assertEqual(passwords, [('fixture', AUTH)])
