"""Copy a complete local Studio profile without changing the working database."""
from contextlib import closing
from pathlib import Path
from shutil import copyfile, rmtree
from sqlite3 import connect, Error as SQLiteError
from time import monotonic

import release_manifest
from render import ASSET
from site_fonts import FONT_FILE

DATABASE = 'studio.sqlite3'
BACKUP_TIMEOUT = 120


def profile_backup(source, target):
    source, target = Path(source).resolve(), Path(target)
    database, media = source / DATABASE, source / 'assets'
    if (not database.is_file() or database.is_symlink() or not media.is_dir()
            or media.is_symlink() or media.is_junction()):
        raise ValueError('Профиль должен содержать локальную базу Studio и каталог assets.')
    if target.resolve().is_relative_to(media):
        raise ValueError('Выберите каталог копии вне каталога медиафайлов.')
    target.mkdir()
    try:
        copy_profile(database, media, target)
    except (OSError, ValueError):
        rmtree(target, ignore_errors=True)
        raise


def copy_profile(database, media, target):
    deadline = monotonic() + BACKUP_TIMEOUT

    def check_time(status, remaining, total):
        if monotonic() >= deadline:
            raise ValueError('Истёк срок создания резервной копии SQLite.')

    try:
        uri = database.as_uri() + '?mode=ro'
        with closing(connect(uri, uri=True)) as live, closing(connect(target / DATABASE)) as saved:
            live.backup(saved, pages=64, progress=check_time)
            if saved.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise ValueError('Проверка резервной копии SQLite не прошла.')
            if not saved.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='projects'").fetchone():
                raise ValueError('Выбранная база не содержит проекты Studio.')
    except SQLiteError as exc:
        raise ValueError('Не удалось прочитать данные профиля Studio.') from exc
    files = target / 'assets'
    files.mkdir()
    for asset in sorted(media.iterdir()):
        if not (ASSET.fullmatch(asset.name) or FONT_FILE.fullmatch(asset.name)):
            continue
        if asset.is_symlink() or not asset.is_file():
            raise ValueError('Каталог профиля содержит неподдерживаемый медиафайл.')
        copy = files / asset.name
        copyfile(asset, copy)
        stem = asset.name.split('.', 1)[0]
        if release_manifest.DIGEST.fullmatch(stem) and release_manifest.fingerprint(copy)[1] != stem:
            raise ValueError('Медиафайл не совпал со своим именем по SHA-256.')
