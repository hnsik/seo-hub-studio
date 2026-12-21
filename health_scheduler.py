"""Persist and run local checks of explicitly configured public URLs."""
from ipaddress import ip_address
import logging
from sqlite3 import Error as SQLiteError
from time import time
from urllib.parse import urlsplit
from uuid import uuid4

import site_health
from storage import Conflict

INTERVALS = (15, 60, 360, 1440, 10080)
CHECK_INTERVAL = 5
LEASE_SECONDS = 300


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS health_schedules(
        project_id TEXT PRIMARY KEY, url TEXT NOT NULL, interval_minutes INTEGER NOT NULL,
        enabled INTEGER NOT NULL, revision INTEGER NOT NULL, next_at INTEGER, last_checked INTEGER,
        lease TEXT, lease_until INTEGER
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS health_schedule_due ON health_schedules(next_at) WHERE enabled=1')


def get(db, project, now=None):
    clock = int(time()) if now is None else now
    row = db.execute('''SELECT url,interval_minutes,enabled,revision,next_at,last_checked,lease_until
        FROM health_schedules WHERE project_id=?''', (project,)).fetchone()
    if row is None:
        return None
    saved = dict(row)
    lease_until = saved.pop('lease_until')
    return dict(saved, enabled=bool(saved['enabled']), running=bool(lease_until and lease_until > clock))


def scheduled_url(value):
    url = site_health.validate_url(value)
    parts = urlsplit(url)
    if parts.port not in (None, 443 if parts.scheme == 'https' else 80):
        raise ValueError('Укажите публичный URL со стандартным портом.')
    host = parts.hostname.rstrip('.')
    try:
        address = ip_address(host)
    except ValueError:
        valid = '.' in host and not host.lower().endswith('.localhost')
    else:
        valid = address.is_global and not (address.is_multicast or address.is_reserved)
    if not valid:
        raise ValueError('Для расписания нужен публичный адрес сайта.')
    return url


def configure(store, raw, now=None):
    project = store.get(raw.get('id'))['id']
    revision, enabled, interval = raw.get('revision'), raw.get('enabled'), raw.get('interval_minutes')
    if type(revision) is not int or type(enabled) is not bool or type(interval) is not int or interval not in INTERVALS:
        raise ValueError('Проверьте настройки расписания.')
    clock = int(time()) if now is None else now
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        previous = get(db, project, clock)
        if revision != (previous['revision'] if previous else 0):
            raise Conflict('Расписание изменилось. Откройте его заново.')
        if previous is None and not enabled:
            return None
        url = scheduled_url(raw.get('url')) if enabled else previous['url']
        if previous and (previous['url'], previous['interval_minutes'], previous['enabled']) == (url, interval, enabled):
            return previous
        last_checked = previous['last_checked'] if previous and previous['url'] == url else None
        next_at = clock if enabled else None
        if previous and previous['enabled'] and previous['url'] == url and last_checked is not None and enabled:
            next_at = max(clock, last_checked + interval * 60)
        db.execute('''INSERT INTO health_schedules VALUES (?,?,?,?,?,?,?,NULL,NULL)
            ON CONFLICT(project_id) DO UPDATE SET url=excluded.url,interval_minutes=excluded.interval_minutes,
                enabled=excluded.enabled,revision=excluded.revision,next_at=excluded.next_at,
                last_checked=excluded.last_checked,lease=NULL,lease_until=NULL''',
                   (project, url, interval, enabled, revision + 1, next_at, last_checked))
        return get(db, project, clock)


def claim(store, now):
    with store.connect() as db:
        row = db.execute('''UPDATE health_schedules SET lease=?,lease_until=?
            WHERE project_id=(
                SELECT project_id FROM health_schedules WHERE enabled=1 AND next_at<=?
                  AND (lease_until IS NULL OR lease_until<=?)
                  AND project_id IN (SELECT id FROM projects)
                ORDER BY next_at,project_id LIMIT 1
            )
            RETURNING project_id,url,interval_minutes,revision,lease''',
                         (uuid4().hex, now + LEASE_SECONDS, now, now)).fetchone()
    return dict(row) if row else None


def complete(store, job, report, now):
    with store.connect() as db:
        changed = db.execute('''UPDATE health_schedules SET next_at=?,last_checked=?,lease=NULL,lease_until=NULL
            WHERE project_id=? AND enabled=1 AND revision=? AND lease=?''',
                             (now + job['interval_minutes'] * 60, now, job['project_id'], job['revision'], job['lease']))
        if changed.rowcount:
            return site_health.save(db, job['project_id'], dict(report, source='scheduled'))
    return None


def run_due(store):
    job = claim(store, int(time()))
    if job is None:
        return False
    try:
        report = site_health.capture(job['url'])
    except Exception:
        logging.getLogger(__name__).exception('Could not evaluate scheduled site check')
        report = dict(requested=job['url'], url=job['url'], http=None, headers_ms=None, findings=[],
                      error='Не удалось выполнить автоматическую проверку адреса.')
    complete(store, job, report, int(time()))
    return True


def monitor(store, stop):
    while not stop.is_set():
        try:
            if run_due(store):
                continue
        except (SQLiteError, OSError, ValueError):
            logging.getLogger(__name__).exception('Scheduled site check did not complete')
        stop.wait(CHECK_INTERVAL)
