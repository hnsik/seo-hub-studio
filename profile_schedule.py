"""Persist a local schedule and keep a rolling library of portable profile copies."""
from datetime import UTC, datetime
import logging
from pathlib import Path
import re
from sqlite3 import Error as SQLiteError
from tempfile import TemporaryDirectory
from time import time
from uuid import uuid4

import profile_archive
from storage import Conflict

DAY = 86_400
RETRY = 3600
LEASE = 3600
BACKUP_NAME = re.compile(r'SEOHubStudio-\d{8}-\d{6}-[a-f0-9]{12}\.zip')
LOG = logging.getLogger(__name__)


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS profile_backup_schedule (
        id INTEGER PRIMARY KEY CHECK (id=1), revision INTEGER NOT NULL DEFAULT 0,
        interval_days INTEGER NOT NULL DEFAULT 0, keep INTEGER NOT NULL DEFAULT 5,
        next_at INTEGER, last_at INTEGER, last_error TEXT NOT NULL DEFAULT '', lease TEXT, lease_until INTEGER
    )''')
    db.execute('INSERT OR IGNORE INTO profile_backup_schedule (id) VALUES (1)')


def library(root, create=False):
    directory = root / 'profile-backups'
    if directory.is_symlink() or directory.is_junction() or (directory.exists() and not directory.is_dir()):
        raise ValueError('Каталог автоматических копий должен быть локальной папкой Studio.')
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    return directory


def backup_files(directory):
    if not directory.exists():
        return []
    return sorted((path for path in directory.iterdir() if BACKUP_NAME.fullmatch(path.name)
                   and not path.is_symlink() and path.is_file()), reverse=True)


def backup_path(root, name):
    if not isinstance(name, str) or not BACKUP_NAME.fullmatch(name):
        raise ValueError('Выберите сохранённую копию профиля.')
    path = library(root) / name
    if path.is_symlink() or not path.is_file():
        raise KeyError('Автоматическая копия профиля недоступна.')
    return path


class Scheduler:
    def __init__(self, store, lock, clock=time):
        self.store = store
        self.lock = lock
        self.clock = clock

    def status(self):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM profile_backup_schedule WHERE id=1').fetchone()
        settings = {key: row[key] for key in ('revision', 'interval_days', 'keep', 'next_at', 'last_at', 'last_error')}
        settings['running'] = bool(row['lease_until'] and row['lease_until'] > self.clock())
        copies = []
        for path in backup_files(library(self.store.root)):
            try:
                info = path.stat()
            except FileNotFoundError:
                continue
            copies.append(dict(name=path.name, size=info.st_size, created=int(info.st_mtime)))
        return dict(settings=settings, copies=copies)

    def configure(self, data):
        days, keep, revision = (data.get(key) for key in ('interval_days', 'keep', 'revision'))
        if (type(days) is not int or days not in (0, 1, 7) or type(keep) is not int or keep not in (3, 5, 10)
                or type(revision) is not int):
            raise ValueError('Выберите период и число резервных копий.')
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT * FROM profile_backup_schedule WHERE id=1').fetchone()
            if previous['revision'] != revision:
                raise Conflict('Расписание изменилось. Откройте сохранённые настройки заново.')
            if (days, keep) != (previous['interval_days'], previous['keep']):
                due = previous['next_at'] if days == previous['interval_days'] else (int(self.clock()) if days else None)
                db.execute('''UPDATE profile_backup_schedule SET interval_days=?,keep=?,next_at=?,
                              revision=revision+1,last_error='' WHERE id=1''', (days, keep, due))
        return self.status()

    def check_due(self):
        now = int(self.clock())
        with self.store.connect() as db:
            due = db.execute('''SELECT 1 FROM profile_backup_schedule
                WHERE id=1 AND interval_days>0 AND next_at<=? AND (lease_until IS NULL OR lease_until<=?)''',
                             (now, now)).fetchone()
        if due is None:
            return False
        if not self.lock.acquire(blocking=False):
            return False
        try:
            lease = uuid4().hex
            with self.store.connect() as db:
                claim = db.execute('''UPDATE profile_backup_schedule SET lease=?,lease_until=?
                    WHERE id=1 AND interval_days>0 AND next_at<=? AND (lease_until IS NULL OR lease_until<=?)
                    RETURNING id''', (lease, now + LEASE, now, now)).fetchone()
            if not claim:
                return False
            try:
                directory = library(self.store.root, create=True)
                with TemporaryDirectory(dir=directory) as temporary:
                    staging = Path(temporary) / 'backup.zip'
                    profile_archive.write_archive(self.store.root, staging)
                    self.complete(lease, staging, directory)
            except (OSError, ValueError) as exc:
                message = str(exc) if isinstance(exc, ValueError) else 'Не удалось записать ZIP. Проверьте свободное место и доступ к папке.'
                self.complete(lease, error=message)
            return True
        finally:
            self.lock.release()

    def complete(self, lease, staging=None, directory=None, error=''):
        now = int(self.clock())
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM profile_backup_schedule WHERE lease=?', (lease,)).fetchone()
            if row is None:
                return
            days, last = row['interval_days'], row['last_at']
            due = None
            if days:
                due = now + (RETRY if error else days * DAY)
                if staging is not None:
                    stamp = datetime.fromtimestamp(now, UTC).strftime('%Y%m%d-%H%M%S')
                    archive = directory / f'SEOHubStudio-{stamp}-{lease[:12]}.zip'
                    staging.replace(archive)
                    last = now
                    obsolete = [path for path in backup_files(directory) if path != archive][row['keep'] - 1:]
                    for path in obsolete:
                        try:
                            path.unlink(missing_ok=True)
                        except OSError:
                            LOG.warning('Could not rotate an old profile archive')
            db.execute('''UPDATE profile_backup_schedule SET next_at=?,last_at=?,last_error=?,
                          lease=NULL,lease_until=NULL WHERE id=1''', (due, last, error if days else ''))

    def monitor(self, stop):
        while not stop.is_set():
            try:
                self.check_due()
            except SQLiteError:
                LOG.error('Could not check scheduled profile backups')
            stop.wait(5)
