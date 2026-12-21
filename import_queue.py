"""Persistent, sequential imports of complete editable projects."""
from datetime import UTC, datetime
import json
import logging
from time import time
from urllib.parse import urldefrag, urlsplit
from uuid import uuid4

import import_capture
import import_measurements
import importer
from render import external

PENDING_LIMIT = 20
HISTORY_LIMIT = 50
LEASE_SECONDS = 240
ACTIVE = ('queued', 'running', 'cancelling', 'paused')
OPTIONS = ('include_image', 'include_gallery', 'include_favicon', 'capture_styles', 'render_dynamic')


def now():
    return datetime.now(UTC).isoformat()


def create_tables(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS import_jobs (
            id TEXT PRIMARY KEY, label TEXT NOT NULL, options TEXT NOT NULL, html BLOB,
            state TEXT NOT NULL, stage TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL,
            started TEXT, finished TEXT, attempts INTEGER NOT NULL DEFAULT 0, lease REAL,
            worker TEXT, message TEXT NOT NULL DEFAULT '', project TEXT, report TEXT
        )
    """)


def public_job(row):
    job = dict(row)
    if job['report']:
        job['report'] = json.loads(job['report'])
    return job


def jobs(db, ids=None):
    fields = ('id,label,state,stage,created,updated,started,finished,attempts,message,project,report')
    if ids is not None:
        return [public_job(db.execute(f'SELECT {fields} FROM import_jobs WHERE id=?', (ident,)).fetchone())
                for ident in ids]
    return [public_job(row) for row in db.execute(f'''
        SELECT {fields} FROM import_jobs ORDER BY
            CASE WHEN state IN ('running','cancelling') THEN 0
                 WHEN state='queued' THEN 1 WHEN state='paused' THEN 2 ELSE 3 END,
            CASE WHEN state='queued' THEN updated END,
            updated DESC, rowid
    ''')]


def enqueue_urls(store, data):
    urls = data.get('urls')
    if not isinstance(urls, list) or not 1 <= len(urls) <= PENDING_LIMIT:
        raise ValueError(f'Укажите от 1 до {PENDING_LIMIT} адресов.')
    options = {key: data.get(key) is True for key in OPTIONS}
    entries = []
    seen = set()
    for item in urls:
        if not isinstance(item, str) or not 1 <= len(item.strip()) <= 2000 or not external(item.strip()):
            raise ValueError('Укажите публичные HTTP(S)-адреса страниц.')
        url = urldefrag(item.strip())[0]
        parts = urlsplit(url)
        if parts.username is not None or parts.password is not None:
            raise ValueError('Введите адрес без учётных данных.')
        if parts.port not in (None, 443 if parts.scheme == 'https' else 80):
            raise ValueError('Для импорта нужен стандартный порт HTTP или HTTPS.')
        if url not in seen:
            seen.add(url)
            entries.append((parts.netloc + (parts.path or '/'), dict(options, url=url), None))
    return enqueue(store, entries)


def enqueue_file(store, name, html, options):
    if not html or len(html) > importer.MAX_BYTES:
        raise ValueError('Недопустимый размер HTML-файла.')
    label = name.replace('\\', '/').rsplit('/', 1)[-1].strip()[:150] or 'Локальный HTML'
    flags = {key: options.get(key) is True for key in ('capture_styles', 'render_dynamic')}
    return enqueue(store, [(label, flags, html)])


def active_count(db):
    return db.execute("SELECT count(*) FROM import_jobs WHERE state IN (?,?,?,?)", ACTIVE).fetchone()[0]


def trim_history(db):
    db.execute("""
        DELETE FROM import_jobs WHERE id IN (
            SELECT id FROM import_jobs WHERE state IN ('completed','failed','cancelled')
            ORDER BY updated DESC, rowid DESC LIMIT -1 OFFSET ?
        )
    """, (HISTORY_LIMIT,))


def enqueue(store, entries):
    stamp = now()
    rows = [(uuid4().hex, label, json.dumps(options), html, stamp, stamp) for label, options, html in entries]
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if active_count(db) + len(entries) > PENDING_LIMIT:
            raise ValueError(f'Одновременно в очереди может быть до {PENDING_LIMIT} незавершённых задач.')
        db.executemany("""
            INSERT INTO import_jobs (id,label,options,html,state,stage,created,updated)
            VALUES (?,?,?,?,'queued','queued',?,?)
        """, rows)
        return jobs(db, [row[0] for row in rows])


def control(store, data):
    ident, action = data.get('id'), data.get('action')
    if not isinstance(ident, str):
        raise ValueError('Укажите задачу импорта.')
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        job = db.execute('SELECT state FROM import_jobs WHERE id=?', (ident,)).fetchone()
        if job is None:
            raise KeyError('Задача импорта не найдена.')
        previous = job['state']
        state = None
        if action == 'pause' and previous == 'queued':
            state = 'paused'
        elif action == 'cancel' and previous in ('queued', 'running', 'paused'):
            state = 'cancelling' if previous == 'running' else 'cancelled'
        elif action == 'retry' and previous in ('paused', 'failed', 'cancelled'):
            if previous != 'paused' and active_count(db) >= PENDING_LIMIT:
                raise ValueError(f'В очереди уже {PENDING_LIMIT} незавершённых задач.')
            state = 'queued'
        if state is None:
            raise ValueError('Действие недоступно для текущего состояния задачи.')
        stamp = now()
        if state == 'queued':
            db.execute("""
                UPDATE import_jobs SET state=?,stage=?,updated=?,started=NULL,finished=NULL,message=''
                WHERE id=?
            """, (state, state, stamp, ident))
        else:
            db.execute('UPDATE import_jobs SET state=?,stage=?,updated=?,finished=? WHERE id=?',
                       (state, state, stamp, stamp if state == 'cancelled' else None, ident))
        result = jobs(db, [ident])[0]
        trim_history(db)
        return result


class Interrupted(Exception):
    pass


class ImportQueue:
    def __init__(self, store):
        self.store = store
        self.worker = uuid4().hex

    def claim(self):
        stamp, current = now(), time()
        with self.store.connect() as db:
            if not db.execute("SELECT 1 FROM import_jobs WHERE state='queued' OR lease <= ?", (current,)).fetchone():
                return None
            db.execute('BEGIN IMMEDIATE')
            expired = db.execute("""
                UPDATE import_jobs SET
                  state=CASE WHEN state='cancelling' THEN 'cancelled' ELSE 'paused' END,
                  stage=CASE WHEN state='cancelling' THEN 'cancelled' ELSE 'paused' END,
                  updated=?, finished=CASE WHEN state='cancelling' THEN ? END,
                  message='Предыдущий сеанс Studio завершился во время импорта.', lease=NULL, worker=NULL
                WHERE state IN ('running','cancelling') AND lease <= ?
            """, (stamp, stamp, current))
            if expired.rowcount:
                trim_history(db)
            if db.execute("SELECT 1 FROM import_jobs WHERE state IN ('running','cancelling')").fetchone():
                return None
            job = db.execute("SELECT * FROM import_jobs WHERE state='queued' ORDER BY updated, rowid LIMIT 1").fetchone()
            if job:
                db.execute("""
                    UPDATE import_jobs SET state='running',stage='load',started=?,updated=?,
                    attempts=attempts+1,lease=?,worker=? WHERE id=?
                """, (stamp, stamp, current + LEASE_SECONDS, self.worker, job['id']))
            return job

    def advance(self, ident, stage, stop):
        if stop.is_set():
            raise Interrupted
        with self.store.connect() as db:
            current = time()
            updated = db.execute("""
                UPDATE import_jobs SET stage=?,updated=?,lease=?
                WHERE id=? AND worker=? AND state='running' AND lease > ?
            """, (stage, now(), current + LEASE_SECONDS, ident, self.worker, current))
            if not updated.rowcount:
                raise Interrupted

    def prepare(self, job, stop):
        ident = job['id']
        data = json.loads(job['options'])
        html, source, observation = import_capture.load_source(data, job['html'])
        if data['capture_styles'] or data['render_dynamic']:
            self.advance(ident, 'snapshot', stop)
            capture = import_capture.prepare_capture(data, self.store.assets, html, source, observation)
            self.advance(ident, 'measure', stop)
            profiles = import_measurements.collect(capture)
            self.advance(ident, 'convert', stop)
            return capture.prepare_project(self.store.assets, profiles)
        self.advance(ident, 'convert', stop)
        gallery = data.get('include_gallery')
        images = self.store.assets if gallery or data.get('include_image') else None
        favicon = self.store.assets if data.get('include_favicon') else None
        report = {}
        project = importer.import_page(html, source, observation, images, gallery, report, favicon_assets=favicon)
        return project, report

    def finish(self, ident, stop, result=None, error=''):
        stamp = now()
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            job = db.execute('SELECT state,lease FROM import_jobs WHERE id=? AND worker=?',
                             (ident, self.worker)).fetchone()
            if not job:
                return
            project, report = None, None
            if job['state'] == 'cancelling':
                state, error = 'cancelled', ''
            elif stop.is_set() or job['lease'] <= time():
                state, error = 'paused', 'Импорт прерван. Его можно запустить повторно.'
            elif error:
                state = 'failed'
            elif result is not None:
                state = 'completed'
                project = self.store.insert(db, result[0])
                report = json.dumps(result[1], ensure_ascii=False)
            else:
                return
            db.execute("""
                UPDATE import_jobs SET state=?,stage=?,updated=?,finished=?,worker=NULL,lease=NULL,
                message=?,project=?,report=?,html=CASE WHEN ?='completed' THEN NULL ELSE html END
                WHERE id=?
            """, (state, state, stamp, None if state == 'paused' else stamp, error, project, report, state, ident))
            trim_history(db)

    def run_one(self, stop):
        if stop.is_set() or (job := self.claim()) is None:
            return False
        try:
            result = self.prepare(job, stop)
            self.finish(job['id'], stop, result=result)
        except Interrupted:
            self.finish(job['id'], stop)
        except (ValueError, OSError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else 'Не удалось обработать файл импорта.'
            self.finish(job['id'], stop, error=reason[:500] or 'Не удалось завершить импорт.')
        except Exception:
            logging.getLogger(__name__).exception('Import job failed')
            self.finish(job['id'], stop, error='Не удалось завершить импорт. Повторите задачу.')
        return True

    def monitor(self, stop):
        while not stop.is_set():
            try:
                if self.run_one(stop):
                    continue
            except Exception:
                logging.getLogger(__name__).exception('Import queue unavailable')
            stop.wait(0.75)
