"""Local workspace settings, durable Telegram queue, and delivery worker."""
from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
import json
import logging
import os
import re
from sqlite3 import Error as SQLiteError
from threading import Lock
from time import time
from uuid import uuid4

import domain_expiration
from schedule_credentials import dpapi
from storage import Conflict
import telegram_api
import telegram_events

INTERVALS = (5, 15, 60, 360, 1440)
CHECK_SECONDS = 5
LEASE_SECONDS = 90
QUEUE_AGE = 7 * 86400
HISTORY_SIZE = 100
MAX_BATCH = 50
HHMM = re.compile(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]')
TEST_TEXT = 'SEO Hub Studio\nТестовое уведомление. Этот чат настроен для доставки.'


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS telegram_settings(
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL DEFAULT 0,
        salt TEXT NOT NULL, generation INTEGER NOT NULL DEFAULT 0,
        enabled INTEGER NOT NULL DEFAULT 0, chat TEXT NOT NULL DEFAULT '', credential BLOB,
        categories TEXT NOT NULL DEFAULT '[]', interval_minutes INTEGER NOT NULL DEFAULT 15,
        grouped INTEGER NOT NULL DEFAULT 1, quiet_start TEXT NOT NULL DEFAULT '', quiet_end TEXT NOT NULL DEFAULT '',
        next_at INTEGER NOT NULL DEFAULT 0
    )''')
    db.execute('INSERT OR IGNORE INTO telegram_settings(id,salt) VALUES (1,?)', (uuid4().hex,))
    db.execute("""CREATE TABLE IF NOT EXISTS telegram_queue(
        id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT NOT NULL, project TEXT,
        created INTEGER NOT NULL, generation INTEGER NOT NULL,
        state TEXT NOT NULL DEFAULT 'waiting', attempts INTEGER NOT NULL DEFAULT 0,
        lease TEXT, lease_until INTEGER, finished INTEGER
    )""")
    db.execute('CREATE INDEX IF NOT EXISTS telegram_queue_pending ON telegram_queue(state,generation,id)')
    telegram_events.create_tables(db)
    telegram_events.create_triggers(db)


def current(db):
    return db.execute('SELECT * FROM telegram_settings WHERE id=1').fetchone()


def time_fields(raw):
    start, end = raw.get('quiet_start', ''), raw.get('quiet_end', '')
    if start == end == '':
        return start, end
    if (not isinstance(start, str) or not isinstance(end, str)
            or not HHMM.fullmatch(start) or not HHMM.fullmatch(end) or start == end):
        raise ValueError('Укажите разные начало и конец тихих часов или оставьте оба поля пустыми.')
    return start, end


def quiet(moment, start, end):
    if not start:
        return False
    current_time = moment.strftime('%H:%M')
    return start <= current_time < end if start < end else current_time >= start or current_time < end


def protect_context(row, chat):
    return sha256(f'SEO Hub Studio Telegram v1/{row["salt"]}/{chat}'.encode()).digest()


def expire(db, now):
    db.execute("""UPDATE telegram_queue SET state='unknown',finished=?,lease=NULL,lease_until=NULL
        WHERE state='sending' AND lease_until<=?""", (now, now))
    db.execute("""UPDATE telegram_queue SET state='expired',finished=?
        WHERE state='waiting' AND created<?""", (now, now - QUEUE_AGE))
    db.execute("""DELETE FROM telegram_queue WHERE finished IS NOT NULL AND id NOT IN (
        SELECT id FROM telegram_queue WHERE finished IS NOT NULL ORDER BY id DESC LIMIT ?)""", (HISTORY_SIZE,))


def busy(db, now):
    return db.execute("SELECT 1 FROM telegram_queue WHERE state='sending' AND lease_until>? LIMIT 1",
                      (now,)).fetchone() is not None


def claim(db, ids, now):
    lease = uuid4().hex
    slots = ','.join('?' for _ in ids)
    db.execute(f"""UPDATE telegram_queue SET state='sending',attempts=attempts+1,lease=?,lease_until=?
        WHERE id IN ({slots})""", (lease, now + LEASE_SECONDS, *ids))
    return lease


def domain_events(db, now):
    clock = datetime.fromtimestamp(now, UTC)
    for report in domain_expiration.reminders(db, clock, include_project_id=True):
        project = report['project_id']
        state = f"{report['expiration']}/{report['threshold']}/{report['expired']}"
        telegram_events.observe(db, 'domain', (project, report['domain']), state, project, now=now)


class Notifier:
    def __init__(self, store, *, clock=time, local_time=datetime.fromtimestamp):
        self.store = store
        self.clock = clock
        self.local_time = local_time
        self.lock = Lock()
        self.memory_token = None

    def token(self, row):
        if row['credential'] is not None and os.name == 'nt':
            try:
                return telegram_api.bot_token(dpapi(row['credential'], protect_context(row, row['chat']),
                                                    protect=False).decode())
            except (OSError, ValueError):
                return ''
        if self.memory_token and self.memory_token[0] == row['generation']:
            return self.memory_token[1]
        return ''

    def settings(self):
        with self.lock, self.store.connect() as db:
            row = current(db)
            fields = ('revision', 'chat', 'interval_minutes', 'quiet_start', 'quiet_end')
            return dict({key: row[key] for key in fields}, enabled=bool(row['enabled']), grouped=bool(row['grouped']),
                        categories=json.loads(row['categories']), token_ready=bool(self.token(row)),
                        options=telegram_events.CATEGORIES, intervals=INTERVALS)

    def configure(self, raw):
        revision, enabled, grouped = (raw.get(key) for key in ('revision', 'enabled', 'grouped'))
        interval, categories = raw.get('interval_minutes'), raw.get('categories')
        if (type(revision) is not int or type(enabled) is not bool or type(grouped) is not bool
                or type(interval) is not int or interval not in INTERVALS or not isinstance(categories, list)
                or len(categories) > len(telegram_events.CATEGORIES)
                or any(not isinstance(key, str) or key not in telegram_events.CATEGORIES for key in categories)
                or (enabled and not categories)):
            raise ValueError('Проверьте параметры уведомлений и выберите категории.')
        categories = list(dict.fromkeys(categories))
        start, end = time_fields(raw)
        chat = raw.get('chat')
        token = raw.get('token', '')
        if chat != '' or enabled or token:
            telegram_api.chat_id(chat)
        if token != '':
            telegram_api.bot_token(token)
        now = int(self.clock())
        with self.lock:
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                row = current(db)
                if revision != row['revision'] or busy(db, now):
                    raise Conflict('Настройки изменились или идёт отправка. Обновите окно и повторите.')
                if enabled and (not token and (chat != row['chat'] or not self.token(row))):
                    raise ValueError('Введите токен для выбранного чата.')
                if chat != row['chat'] and chat and not token:
                    raise ValueError('Для смены чата снова введите токен бота.')
                changing = bool(token or chat != row['chat'])
                generation = row['generation'] + int(changing)
                saved = row['credential']
                if changing:
                    saved = None
                    if token and os.name == 'nt':
                        try:
                            saved = dpapi(token.encode(), protect_context(row, chat), protect=True)
                        except OSError:
                            raise ValueError('Windows не удалось защитить токен Telegram.') from None
                db.execute('''UPDATE telegram_settings SET revision=?,generation=?,enabled=?,chat=?,credential=?,
                    categories=?,interval_minutes=?,grouped=?,quiet_start=?,quiet_end=?,next_at=? WHERE id=1''',
                           (revision + 1, generation, int(enabled), chat, saved, json.dumps(categories), interval,
                            int(grouped), start, end, 0 if changing else row['next_at']))
                db.execute("""UPDATE telegram_queue SET state='cancelled',finished=? WHERE state='waiting'
                    AND (?=0 OR generation<>? OR category NOT IN (SELECT value FROM json_each(?)))""",
                           (now, int(enabled), generation, json.dumps(categories)))
                if changing or (enabled and not row['enabled']) or 'domain' not in categories:
                    db.execute("DELETE FROM telegram_observations WHERE category='domain'")
                expire(db, now)
            if changing:
                self.memory_token = (generation, token) if token and os.name != 'nt' else None
        return self.settings()

    def history(self):
        with self.store.connect() as db:
            return [dict(row) for row in db.execute('''SELECT telegram_queue.id, category, created, finished, state,
                attempts, projects.name AS project
                FROM telegram_queue LEFT JOIN projects ON projects.id=telegram_queue.project
                ORDER BY telegram_queue.id DESC LIMIT ?''', (HISTORY_SIZE,))]

    def finish(self, lease, outcome, delay, *, test=False):
        now = int(self.clock())
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if outcome == 'retry' and not test:
                affected = db.execute("""UPDATE telegram_queue SET state=CASE WHEN attempts<4 THEN 'waiting' ELSE 'rejected' END,
                    finished=CASE WHEN attempts<4 THEN NULL ELSE ? END,lease=NULL,lease_until=NULL
                    WHERE lease=? AND state='sending'""", (now, lease)).rowcount
                if affected:
                    db.execute('UPDATE telegram_settings SET next_at=max(next_at,?) WHERE id=1', (now + delay,))
            else:
                result = 'rejected' if outcome == 'retry' else outcome
                db.execute("""UPDATE telegram_queue SET state=?,finished=?,lease=NULL,lease_until=NULL
                    WHERE lease=? AND state='sending'""", (result, now, lease))
            expire(db, now)

    def test(self, raw):
        if raw.get('confirmed') is not True or type(raw.get('revision')) is not int:
            raise ValueError('Подтвердите отправку тестового уведомления.')
        with self.lock:
            now = int(self.clock())
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                row = current(db)
                token = self.token(row)
                if not row['chat'] or not token:
                    raise ValueError('Сохраните чат и токен перед отправкой теста.')
                if raw['revision'] != row['revision'] or busy(db, now):
                    raise Conflict('Обновите окно настроек или дождитесь окончания отправки.')
                ident = db.execute("INSERT INTO telegram_queue(category,created,generation) VALUES ('test',?,?)",
                                   (now, row['generation'])).lastrowid
                lease = claim(db, [ident], now)
            outcome, delay = telegram_api.send_message(token, row['chat'], TEST_TEXT)
            self.finish(lease, outcome, delay, test=True)
            return {'state': 'rejected' if outcome == 'retry' else outcome}

    def run_due(self):
        with self.lock:
            return self.deliver()

    def deliver(self):
        now = int(self.clock())
        with self.store.connect() as db:
            row = current(db)
            token = self.token(row)
            if not row['enabled'] or not token:
                return False
            db.execute('BEGIN IMMEDIATE')
            row = current(db)
            if not row['enabled'] or token != self.token(row):
                return False
            expire(db, now)
            if 'domain' in json.loads(row['categories']):
                domain_events(db, now)
            if (busy(db, now) or row['next_at'] > now
                    or quiet(self.local_time(now), row['quiet_start'], row['quiet_end'])):
                return False
            events = db.execute("""SELECT id,category FROM telegram_queue WHERE state='waiting' AND generation=?
                ORDER BY id LIMIT ?""", (row['generation'], MAX_BATCH if row['grouped'] else 1)).fetchall()
            if not events:
                return False
            lease = claim(db, [event['id'] for event in events], now)
            db.execute('UPDATE telegram_settings SET next_at=? WHERE id=1', (now + row['interval_minutes'] * 60,))
        counts = Counter(event['category'] for event in events)
        lines = [f'{telegram_events.CATEGORIES[key]} × {count}' if count > 1 else telegram_events.CATEGORIES[key]
                 for key, count in counts.items()]
        outcome, delay = telegram_api.send_message(token, row['chat'], 'SEO Hub Studio\n' + '\n'.join(lines))
        self.finish(lease, outcome, delay)
        return True

    def monitor(self, stop):
        while not stop.is_set():
            try:
                self.run_due()
            except (SQLiteError, OSError, ValueError):
                logging.getLogger(__name__).error('Telegram notification worker could not process the queue')
            stop.wait(CHECK_SECONDS)
