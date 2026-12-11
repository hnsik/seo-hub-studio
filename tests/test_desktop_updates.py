from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPException
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

from app import make_server
import desktop_updates
import finance
import github_api
from profile_backup import profile_backup
import release_download
import release_manifest
import sign_update
from storage import Conflict
from test_telegram_notifications import CHAT, TOKEN as TELEGRAM_TOKEN

GITHUB_TOKEN = 'demo_read_token_only'
SOURCE = '3' * 40
INSTALLER_BYTES = b'MZ-studio-installer-fixture\x00' * 50


class AssetResponse(BytesIO):
    def getheader(self, key):
        return str(self.getbuffer().nbytes) if key == 'Content-Length' else None


class ReleaseFixture:
    def __init__(self, version='0.2.0'):
        self.key = Ed25519PrivateKey.generate()
        self.release = version
        self.source = SOURCE
        self.binary = INSTALLER_BYTES
        self.status = 'normal'
        self.ready = True
        self.requested = []

    def info(self):
        return dict(format=1, repository=release_manifest.REPOSITORY, version=self.release,
                    platform='windows-x64', installer=release_manifest.INSTALLER, bytes=len(INSTALLER_BYTES),
                    sha256=sha256(INSTALLER_BYTES).hexdigest(), source=SOURCE, changes=['Проверенная тестовая версия'])

    def signed(self):
        if self.status == 'wrong_key':
            return release_manifest.make_envelope(self.info(), Ed25519PrivateKey.generate())
        return release_manifest.make_envelope(self.info(), self.key)

    def latest(self, token):
        if not self.ready:
            return None
        return dict(tag_name='v' + self.release, draft=self.status == 'draft', prerelease=False, assets=[
            dict(id=44, name=release_manifest.MANIFEST, size=len(self.signed()), state='uploaded'),
            dict(id=45, name=release_manifest.INSTALLER, size=len(INSTALLER_BYTES), state='uploaded'),
        ])

    def tag(self, tag, token):
        return self.source

    @contextmanager
    def asset(self, ident, token):
        self.requested.append(ident)
        with AssetResponse(self.signed() if ident == 44 else self.binary) as response:
            yield response

    @contextmanager
    def upstream(self):
        with (patch('release_manifest.trusted_key', return_value=self.key.public_key().public_bytes_raw()),
              patch('release_download.latest', side_effect=self.latest),
              patch('release_download.tag_commit', side_effect=self.tag),
              patch('release_download.asset', self.asset)):
            yield self


class DesktopUpdateTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = self.enterContext(make_server(directory))
        self.store = self.app.store
        self.updates = self.app.updates
        self.fixture = self.enterContext(ReleaseFixture().upstream())
        self.raw = {'token': GITHUB_TOKEN}

    def approve(self):
        release = self.updates.check(self.raw)['release']
        return dict(self.raw, confirm=release['version'], identity=release['identity'])

    def test_signed_update_preserves_profile_and_restores_to_new_directory(self):
        project = self.store.list()[0]
        media = b'demo media contents'
        name = sha256(media).hexdigest() + '.webp'
        (self.store.assets / name).write_bytes(media)
        with self.store.connect() as db:
            finance.record(db, project['id'], dict(day='2026-11-27', currency='USD', kind='cost', category='ai', amount='3.14'))
        plan = self.approve()
        self.assertEqual(self.fixture.requested, [44])
        with self.assertRaises(Conflict):
            self.updates.prepare(dict(plan, confirm='9.0.0'))
        saved = self.updates.prepare(plan)
        self.assertEqual(self.fixture.requested, [44, 44, 45])
        package = saved['package']
        self.assertEqual(Path(package['installer']).read_bytes(), INSTALLER_BYTES)
        backup = Path(package['profile'])
        self.assertEqual((backup / 'assets' / name).read_bytes(), media)
        self.assertNotIn(GITHUB_TOKEN.encode(), self.store.database.read_bytes())
        self.assertNotIn(GITHUB_TOKEN.encode(), (backup / 'studio.sqlite3').read_bytes())
        self.assertEqual(desktop_updates.Updates(self.store).status()['package'], package)
        recovered = backup.parent / 'restored'
        profile_backup(backup, recovered)
        with make_server(recovered) as local:
            self.assertEqual(local.store.get(project['id'])['name'], project['name'])
            with local.store.connect() as db:
                self.assertEqual(finance.report(db, project['id'], '2026-11')['totals'][0]['cost'], 314)
        self.assertEqual((recovered / 'assets' / name).read_bytes(), media)
        with self.assertRaises(FileExistsError):
            profile_backup(backup, recovered)
        Path(package['installer']).write_bytes(INSTALLER_BYTES[:-1] + b'!')
        self.assertNotIn('package', self.updates.status())

    def test_bad_signature_source_or_release_draft_never_stages(self):
        for status in ('wrong_key', 'draft'):
            self.fixture.status = status
            with self.assertRaises(ValueError):
                self.updates.check(self.raw)
        self.fixture.status = 'normal'
        self.fixture.source = '4' * 40
        with self.assertRaisesRegex(ValueError, 'коммит'):
            self.updates.check(self.raw)
        self.assertNotIn('release', self.updates.status())
        self.assertFalse((self.store.root / 'updates').exists())

    def test_new_check_and_withdrawn_release_block_a_stale_confirmation(self):
        old = self.approve()
        self.fixture.release = '0.3.0'
        with self.assertRaisesRegex(Conflict, 'изменился'):
            self.updates.prepare(old)
        self.assertNotIn(45, self.fixture.requested)
        self.updates.check(self.raw)
        self.fixture.release = '0.2.0'
        with self.assertRaisesRegex(Conflict, 'раннюю'):
            self.updates.check(self.raw)
        self.fixture.ready = False
        self.assertEqual(self.updates.check(self.raw)['state'], 'no_release')
        self.assertNotIn('release', self.updates.status())

    def test_corrupted_download_or_profile_never_exposes_a_partial_package(self):
        plan = self.approve()
        self.fixture.binary = INSTALLER_BYTES[:-1] + b'!'
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.updates.prepare(plan)
        root = self.store.root / 'updates'
        self.assertEqual(list(root.iterdir()), [])
        self.fixture.binary = INSTALLER_BYTES
        (self.store.assets / ('f' * 64 + '.webp')).write_bytes(b'corrupted local media')
        with self.assertRaisesRegex(ValueError, 'Медиафайл'):
            self.updates.prepare(plan)
        self.assertEqual(list(root.iterdir()), [])
        self.assertNotIn('package', self.updates.status())

    def test_telegram_queues_once_for_a_verified_newer_version(self):
        self.app.telegram.configure(dict(revision=0, enabled=True, grouped=True, chat=CHAT, token=TELEGRAM_TOKEN,
                                         categories=['version'], interval_minutes=5))
        self.fixture.status = 'wrong_key'
        with self.assertRaises(ValueError):
            self.updates.check(self.raw)
        self.assertEqual(self.app.telegram.history(), [])
        self.fixture.status = 'normal'
        self.updates.check(self.raw)
        self.updates.check(self.raw)
        self.assertEqual([row['category'] for row in self.app.telegram.history()], ['version'])
        self.fixture.release = '0.3.0'
        self.updates.check(self.raw)
        self.assertEqual(len(self.app.telegram.history()), 2)


class ReleaseToolsTests(TestCase):
    def test_offline_signer_produces_verified_payload_and_only_overwrites_by_explicit_removal(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        signer = Ed25519PrivateKey.generate()
        key_file = folder / 'offline.pem'
        key_file.write_bytes(signer.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
        installer = folder / release_manifest.INSTALLER
        installer.write_bytes(INSTALLER_BYTES)
        out = folder / release_manifest.MANIFEST
        pin = sign_update.sign(installer, key_file, SOURCE, ['Тест выпуска'], out)
        details, _ = release_manifest.verify(out.read_bytes(), bytes.fromhex(pin))
        self.assertEqual(details['sha256'], sha256(INSTALLER_BYTES).hexdigest())
        self.assertEqual(details['version'], release_manifest.APP_VERSION)
        with self.assertRaises(FileExistsError):
            sign_update.sign(installer, key_file, SOURCE, ['Другой текст'], out)
        envelope = json.loads(out.read_bytes())
        envelope['signature'] = 'AAAAAAAA'
        with self.assertRaisesRegex(ValueError, 'Подпись'):
            release_manifest.verify(json.dumps(envelope).encode(), bytes.fromhex(pin))

    def test_git_asset_redirect_validates_origin_and_removes_authorization(self):
        first, second = Mock(), Mock()
        first.getresponse.return_value.status = 302
        first.getresponse.return_value.getheader.return_value = 'https://release-assets.githubusercontent.com/a?signature=x'
        second.getresponse.return_value.status = 200
        with patch('release_download.HTTPSConnection', side_effect=(first, second)):
            with release_download.asset(45, GITHUB_TOKEN):
                pass
        headers = first.request.call_args.kwargs['headers']
        self.assertEqual(headers['Authorization'], 'Bearer ' + GITHUB_TOKEN)
        self.assertNotIn('Authorization', second.request.call_args.kwargs['headers'])
        second.close.assert_called_once()
        for location in ('http://release-assets.githubusercontent.com/path',
                         'https://release-assets.githubusercontent.com@elsewhere.example/file',
                         'https://release-assets.githubusercontent.com:443/path'):
            with self.assertRaises(ValueError):
                release_download.cdn_location(location)
        first.getresponse.side_effect = HTTPException('response detail')
        with patch('release_download.HTTPSConnection', return_value=first), self.assertRaises(release_download.Unavailable):
            with release_download.asset(45, GITHUB_TOKEN):
                pass

    def test_404_is_no_release_only_after_reading_the_expected_private_repository(self):
        with patch('github_api.request', side_effect=[github_api.Rejected('fixture', 404),
                                                      dict(full_name=release_manifest.REPOSITORY)]) as api:
            self.assertIsNone(release_download.latest(GITHUB_TOKEN))
            self.assertTrue(api.call_args_list[0].args[0].endswith('/releases/latest'))
            self.assertEqual(api.call_args_list[1].args[0], '/repos/' + release_manifest.REPOSITORY)
        with patch('github_api.request', side_effect=[github_api.Rejected('fixture', 404), {'full_name': 'other/repo'}]):
            with self.assertRaises(release_download.Unavailable):
                release_download.latest(GITHUB_TOKEN)
