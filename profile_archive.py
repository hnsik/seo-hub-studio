"""Portable Studio snapshots with integrity checks and a separate restore directory."""
from contextlib import closing
from datetime import UTC, datetime
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
from sqlite3 import Error as SQLiteError, connect
from stat import S_IFMT, S_IFREG
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED
from zlib import error as ZlibError

from profile_backup import DATABASE, profile_backup
from release_manifest import DIGEST
from render import ASSET
from site_fonts import FONT_FILE
from svg_media import LIMIT as SVG_LIMIT, canonical_svg

MANIFEST = 'profile.json'
FORMAT = 'SEO Hub Studio profile'
MANIFEST_LIMIT = 4 * 1024 * 1024
CONTENT_LIMIT = 4 * 1024 ** 3
ARCHIVE_LIMIT = CONTENT_LIMIT + 16 * 1024 * 1024
ENTRY_LIMIT = 20_000
CHUNK = 1024 * 1024
PROFILE_NAME = re.compile(r'\d{8}-\d{6}-[a-f0-9]{12}')


def content_name(name):
    if name == DATABASE:
        return True
    if not name.startswith('assets/'):
        return False
    suffix = name.removeprefix('assets/')
    return bool(ASSET.fullmatch(suffix) or FONT_FILE.fullmatch(suffix))


def portable_database(path):
    """Reset machine-bound connections and remove their SQLite page remnants."""
    try:
        with closing(connect(path)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA secure_delete=ON')
            if db.execute('PRAGMA journal_mode=DELETE').fetchone()[0] != 'delete':
                raise ValueError('Не удалось подготовить SQLite для архива профиля.')
            tables = {row[1]: row[2] for row in db.execute('PRAGMA main.table_list')}
            if tables.get('projects') != 'table' or set(tables.values()) - {'table'}:
                raise ValueError('Архив содержит неподдерживаемую схему SQLite.')
            if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise ValueError('Проверка базы данных из архива не прошла.')
            with db:
                # Module initialization recreates Studio's notification triggers.
                for name, in db.execute("SELECT name FROM sqlite_schema WHERE type='trigger'").fetchall():
                    quoted = name.replace('"', '""')
                    db.execute(f'DROP TRIGGER "{quoted}"')
                if 'telegram_settings' in tables:
                    db.execute('UPDATE telegram_settings SET enabled=0, credential=NULL')
                if 'scheduled_publications' in tables:
                    db.execute('''UPDATE scheduled_publications SET
                        message=CASE WHEN state='sending' THEN 'Проверьте историю деплоев перед повтором.'
                                     WHEN state IN ('waiting','checking') THEN 'Подготовьте и подтвердите новый план публикации.'
                                     ELSE message END,
                        state=CASE WHEN state='sending' THEN 'unknown'
                                   WHEN state IN ('waiting','checking') THEN 'needs_token' ELSE state END,
                        credential=NULL,credential_owner=NULL,lease=NULL,lease_until=NULL''')
                if 'profile_backup_schedule' in tables:
                    db.execute('''UPDATE profile_backup_schedule SET last_at=NULL,last_error='',lease=NULL,lease_until=NULL,
                        next_at=CASE WHEN interval_days>0 THEN CAST(strftime('%s','now') AS INTEGER) + interval_days * 86400 END''')
            db.execute('VACUUM')
    except SQLiteError as exc:
        raise ValueError('Не удалось прочитать или подготовить базу данных Studio.') from exc


def write_archive(root, destination):
    with TemporaryDirectory(dir=destination.parent) as temporary:
        snapshot = Path(temporary) / 'snapshot'
        profile_backup(root, snapshot)
        portable_database(snapshot / DATABASE)
        files = [snapshot / DATABASE, *sorted((snapshot / 'assets').iterdir())]
        size = sum(path.stat().st_size for path in files)
        if len(files) >= ENTRY_LIMIT or size > CONTENT_LIMIT:
            raise ValueError('Размер профиля превышает предел ZIP в 4 ГиБ или 20 000 файлов.')
        records = {}
        with ZipFile(destination, 'x', ZIP_STORED) as archive:
            for path in files:
                name = path.relative_to(snapshot).as_posix()
                with path.open('rb') as data:
                    records[name] = file_digest(data, 'sha256').hexdigest()
                archive.write(path, name, compress_type=ZIP_DEFLATED if name == DATABASE else ZIP_STORED)
            manifest = dict(format=FORMAT, version=1, sha256=records)
            archive.writestr(MANIFEST, json.dumps(manifest, separators=(',', ':')))


def index_archive(archive):
    entries = archive.infolist()
    indexed = {entry.filename: entry for entry in entries}
    manifest = indexed.pop(MANIFEST, None)
    if len(entries) > ENTRY_LIMIT or len(entries) != len(indexed) + bool(manifest):
        raise ValueError('Архив содержит слишком много файлов или повторяющиеся имена.')
    if not manifest or manifest.file_size > MANIFEST_LIMIT or DATABASE not in indexed:
        raise ValueError('Ожидается ZIP профиля с базой Studio и списком контрольных сумм.')
    if sum(entry.file_size for entry in indexed.values()) > CONTENT_LIMIT:
        raise ValueError('Данные в архиве превышают предел 4 ГиБ.')
    for entry in entries:
        name = entry.filename
        if (entry.orig_filename != name or (name != MANIFEST and not content_name(name))
                or S_IFMT(entry.external_attr >> 16) not in (0, S_IFREG)
                or entry.compress_type not in (ZIP_DEFLATED, ZIP_STORED) or entry.flag_bits & 1
                or (name.endswith('.svg') and entry.file_size > SVG_LIMIT)):
            raise ValueError('В архиве обнаружен неподдерживаемый файл.')
    metadata = json.loads(archive.read(manifest))
    if (not isinstance(metadata, dict) or metadata.get('format') != FORMAT
            or type(metadata.get('version')) is not int or metadata['version'] != 1):
        raise ValueError('Версия архива профиля не поддерживается.')
    digests = metadata.get('sha256')
    if (not isinstance(digests, dict) or digests.keys() != indexed.keys()
            or any(not isinstance(value, str) or not DIGEST.fullmatch(value) for value in digests.values())):
        raise ValueError('Список контрольных сумм не совпадает с файлами архива.')
    return indexed, digests


def extract_profile(source, destination):
    try:
        with ZipFile(source) as archive:
            entries, digests = index_archive(archive)
            (destination / 'assets').mkdir()
            for name, entry in entries.items():
                digest, total = sha256(), 0
                path = destination / name
                with archive.open(entry) as data, path.open('xb') as output:
                    while chunk := data.read(CHUNK):
                        total += len(chunk)
                        if total > entry.file_size:
                            raise ValueError('Размер распакованного файла отличается от заголовка ZIP.')
                        output.write(chunk)
                        digest.update(chunk)
                actual = digest.hexdigest()
                stem = Path(name).stem
                if (total != entry.file_size or actual != digests[name]
                        or (DIGEST.fullmatch(stem) and actual != stem)):
                    raise ValueError('Распакованный файл не прошёл проверку SHA-256.')
                if name.endswith('.svg'):
                    payload = path.read_bytes()
                    if payload != canonical_svg(payload):
                        raise ValueError('В архиве содержится неподготовленный SVG.')
        portable_database(destination / DATABASE)
    except (BadZipFile, UnicodeDecodeError, json.JSONDecodeError, RuntimeError, NotImplementedError, ZlibError) as exc:
        raise ValueError('Не удалось прочитать ZIP профиля Studio.') from exc


def restore_archive(root, source):
    destination = root / 'restored-profiles'
    if destination.is_symlink() or destination.is_junction():
        raise ValueError('Каталог восстановленных профилей должен быть локальным.')
    destination.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=destination) as temporary:
        staged = Path(temporary) / 'profile'
        staged.mkdir()
        extract_profile(source, staged)
        timestamp = datetime.now(UTC).strftime('%Y%m%d-%H%M%S')
        restored = destination / f'{timestamp}-{uuid4().hex[:12]}'
        staged.rename(restored)
    return restored.resolve()


def stage_restore(root, save_upload):
    with TemporaryDirectory(dir=root) as temporary:
        source = Path(temporary) / 'upload.zip'
        with source.open('xb') as stream:
            save_upload(stream)
        return restore_archive(root, source)


def restored_profile(root, name):
    if not isinstance(name, str) or not PROFILE_NAME.fullmatch(name):
        raise ValueError('Выберите восстановленный профиль Studio.')
    directory = root / 'restored-profiles'
    path = directory / name
    if directory.resolve() != root.resolve() / 'restored-profiles' or path.resolve() != directory.resolve() / name:
        raise ValueError('Восстановленный профиль должен находиться в локальном каталоге Studio.')
    database = path / DATABASE
    assets = path / 'assets'
    if not database.is_file() or database.is_symlink() or not assets.is_dir() or assets.is_symlink() or assets.is_junction():
        raise KeyError('Восстановленный профиль не найден.')
    return path.resolve()
