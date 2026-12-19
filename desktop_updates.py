"""Check the signed release channel and prepare installers with profile backups."""
from datetime import UTC, datetime
import os
from pathlib import Path
import re
from shutil import rmtree
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import uuid4

import github_api
from profile_backup import DATABASE, profile_backup
import release_download as download
import release_manifest as manifest
from storage import Conflict
import telegram_events

FOLDER = re.compile(r'[0-9a-f]{32}')


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS desktop_updates(
        id INTEGER PRIMARY KEY CHECK(id=1), version TEXT NOT NULL, identity TEXT NOT NULL,
        signed BLOB NOT NULL, active INTEGER NOT NULL, checked TEXT NOT NULL,
        folder TEXT NOT NULL DEFAULT '', prepared TEXT NOT NULL DEFAULT ''
    )''')


def now():
    return datetime.now(UTC).isoformat()


def current(db):
    return db.execute('SELECT * FROM desktop_updates WHERE id=1').fetchone()


def find_asset(release, name, limit):
    entries = release.get('assets')
    if not isinstance(entries, list) or len(entries) > 100:
        raise ValueError('GitHub не подтвердил файлы готового выпуска.')
    parts = [item for item in entries if isinstance(item, dict) and item.get('name') == name]
    if len(parts) != 1:
        raise ValueError('В выпуске отсутствует однозначный файл ' + name + '.')
    item = parts[0]
    size = item.get('size')
    if type(size) is not int or not 1 <= size <= limit or item.get('state') != 'uploaded':
        raise ValueError('GitHub не подтвердил готовность файла ' + name + '.')
    return download.asset_id(item.get('id')), size


def fetch_release(token, key):
    release = download.latest(token)
    if release is None:
        return 'no_release', None
    if not isinstance(release, dict) or release.get('draft') is not False or release.get('prerelease') is not False:
        raise ValueError('GitHub не подтвердил опубликованный стабильный выпуск.')
    tag = release.get('tag_name')
    if not isinstance(tag, str) or not tag.startswith('v'):
        raise ValueError('Канал обновления ожидает стабильный тег вида v1.2.3.')
    if manifest.version(tag[1:]) <= manifest.version(manifest.APP_VERSION):
        return 'current', None
    manifest_asset, size = find_asset(release, manifest.MANIFEST, manifest.MANIFEST_LIMIT)
    payload = download.read_manifest(manifest_asset, token, size)
    details, identity = manifest.verify(payload, key)
    installer, bytes_expected = find_asset(release, manifest.INSTALLER, manifest.INSTALLER_LIMIT)
    if tag != 'v' + details['version'] or bytes_expected != details['bytes']:
        raise ValueError('Тег или размер опубликованного файла не совпал с подписанным выпуском.')
    if download.tag_commit(tag, token) != details['source']:
        raise ValueError('Тег GitHub указывает на другой коммит выпуска.')
    return 'available', (details, identity, payload, installer)


def package_root(store):
    root = store.root.resolve() / 'updates'
    if root.is_symlink() or root.is_junction() or (root.exists() and not root.is_dir()):
        raise ValueError('Каталог обновлений не может быть перенаправлен.')
    return root


def present(store, row, key, *, show_package=True):
    output = {'installed_version': manifest.APP_VERSION, 'configured': key is not None}
    if row is None or not row['active'] or key is None:
        return output
    try:
        info, identity = manifest.verify(row['signed'], key)
    except ValueError:
        return output
    if (identity != row['identity'] or info['version'] != row['version']
            or manifest.version(info['version']) <= manifest.version(manifest.APP_VERSION)):
        return output
    output['release'] = dict(info, identity=identity, checked=row['checked'])
    if show_package and row['folder'] and FOLDER.fullmatch(row['folder']):
        path = package_root(store) / row['folder']
        setup, snapshot = path / manifest.INSTALLER, path / 'profile'
        database = snapshot / DATABASE
        if (not path.is_symlink() and not path.is_junction() and not setup.is_symlink()
                and not snapshot.is_symlink() and not snapshot.is_junction()
                and not database.is_symlink() and setup.is_file() and database.is_file()):
            try:
                valid = manifest.fingerprint(setup, info['bytes']) == (info['bytes'], info['sha256'])
            except (OSError, ValueError):
                valid = False
            if valid:
                output['package'] = {'installer': str(setup), 'profile': str(snapshot), 'prepared': row['prepared']}
    return output


class Updates:
    def __init__(self, store):
        self.store = store
        self.prepare_lock = Lock()

    def status(self):
        with self.store.connect() as db:
            row = current(db)
        return present(self.store, row, manifest.trusted_key())

    def check(self, raw):
        key = manifest.trusted_key()
        if key is None:
            raise ValueError('В этой сборке отсутствует открытый ключ канала обновления.')
        token = github_api.credentials(raw)
        state, release = fetch_release(token, key)
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous = current(db)
            if release is None:
                if previous:
                    db.execute('UPDATE desktop_updates SET active=0 WHERE id=1')
            else:
                info, identity, signed, _ = release
                if previous:
                    incoming, known = manifest.version(info['version']), manifest.version(previous['version'])
                    if incoming < known or (incoming == known and previous['identity'] != identity):
                        raise Conflict('Канал вернул более раннюю или изменённую версию. Проверьте оформление выпуска.')
                db.execute('''INSERT INTO desktop_updates(id,version,identity,signed,active,checked)
                    VALUES (1,?,?,?,1,?) ON CONFLICT(id) DO UPDATE SET
                    version=excluded.version,signed=excluded.signed,active=1,checked=excluded.checked,
                    folder=CASE WHEN identity=excluded.identity THEN folder ELSE '' END,
                    prepared=CASE WHEN identity=excluded.identity THEN prepared ELSE '' END,
                    identity=excluded.identity''', (info['version'], identity, signed, now()))
                if telegram_events.enabled(db, 'version'):
                    telegram_events.observe(db, 'version', (manifest.REPOSITORY,), info['version'])
            row = current(db)
        return {'state': state, **present(self.store, row, key)}

    def prepare(self, raw):
        if not self.prepare_lock.acquire(blocking=False):
            raise Conflict('Другой установщик уже готовится. Дождитесь результата.')
        try:
            return self.prepare_confirmed(raw)
        finally:
            self.prepare_lock.release()

    def prepare_confirmed(self, raw):
        key = manifest.trusted_key()
        token = github_api.credentials(raw)
        with self.store.connect() as db:
            selected = present(self.store, current(db), key, show_package=False).get('release')
        if (not selected or raw.get('confirm') != selected['version'] or raw.get('identity') != selected['identity']):
            raise Conflict('Сначала проверьте выпуск и подтвердите точный номер версии.')
        state, release = fetch_release(token, key)
        if state != 'available' or not release or release[1] != selected['identity']:
            raise Conflict('Опубликованный выпуск изменился. Выполните проверку снова.')
        info, identity, signed, installer_id = release
        root = package_root(self.store)
        root.mkdir(exist_ok=True)
        folder = uuid4().hex
        target = root / folder
        promoted = False
        try:
            with TemporaryDirectory(prefix='.staging-', dir=root) as staging:
                stage = Path(staging) / 'release'
                stage.mkdir()
                setup = stage / manifest.INSTALLER
                with setup.open('xb') as output:
                    download.stream_installer(installer_id, token, info, output)
                    output.flush()
                    os.fsync(output.fileno())
                with setup.open('rb') as candidate:
                    if candidate.read(2) != b'MZ':
                        raise ValueError('Подписанный файл не имеет заголовка установщика Windows.')
                (stage / manifest.MANIFEST).write_bytes(signed)
                profile_backup(self.store.root, stage / 'profile')
                with self.store.connect() as db:
                    db.execute('BEGIN IMMEDIATE')
                    row = current(db)
                    if not row or not row['active'] or row['identity'] != identity:
                        raise Conflict('Проверенный выпуск изменился во время загрузки.')
                    stage.rename(target)
                    promoted = True
                    db.execute('UPDATE desktop_updates SET folder=?,prepared=? WHERE id=1', (folder, now()))
                    saved = current(db)
        except Exception:
            if promoted:
                rmtree(target, ignore_errors=True)
            raise
        return present(self.store, saved, key)
