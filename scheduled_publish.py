"""Confirm and run local publication schedules for exact saved revisions."""
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
from sqlite3 import Error as SQLiteError
from time import time
from uuid import uuid4

import cloudflare_pages
import deployment_checks
import editorial
import publishing
from schedule_credentials import Credentials
from site_center import audit_project
from storage import Conflict

RUN_WINDOW = 60
LEASE_SECONDS = 180
VISIBLE_FIELDS = ('id', 'studio_id', 'revision', 'provider', 'due', 'target', 'pages', 'preflight',
                  'check_after_publish', 'state', 'message', 'deployment')
CANCELLABLE = ('planned', 'waiting', 'checking')


class Abandoned(Exception):
    """Another request changed the job before deployment submission."""


class MissedDeadline(Exception):
    pass


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS scheduled_publications(
        id TEXT PRIMARY KEY, studio_id TEXT NOT NULL, revision INTEGER NOT NULL, provider TEXT NOT NULL,
        due INTEGER NOT NULL, target TEXT NOT NULL, fingerprint TEXT NOT NULL, pages INTEGER NOT NULL, preflight TEXT NOT NULL,
        check_after_publish INTEGER NOT NULL, state TEXT NOT NULL, message TEXT NOT NULL DEFAULT '',
        deployment TEXT NOT NULL DEFAULT '', credential BLOB, credential_owner TEXT, lease TEXT, lease_until INTEGER
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS scheduled_by_due ON scheduled_publications(state,due)')


def visible(row):
    result = {key: row[key] for key in VISIBLE_FIELDS}
    result['target'] = json.loads(result['target'])
    result['preflight'] = json.loads(result['preflight'])
    result['check_after_publish'] = bool(result['check_after_publish'])
    return result


def get_job(db, project, ident):
    if not isinstance(project, str) or not isinstance(ident, str):
        raise ValueError('Укажите проект и план публикации.')
    row = db.execute('SELECT * FROM scheduled_publications WHERE studio_id=? AND id=?', (project, ident)).fetchone()
    if row is None:
        raise KeyError('План публикации не найден.')
    return row


def selected_project(store, data):
    ident = data.get('id')
    if not isinstance(ident, str):
        raise ValueError('Укажите проект публикации.')
    return store.get(ident)


def target_details(provider, project, raw):
    if provider == 'vercel':
        team, target = publishing.destination(raw, include_project=True)
        mode = publishing.environment(raw)
        domain = publishing.production_domain(project, raw.get('confirmation')) if mode == 'production' else ''
        return dict(team=team, target=target, mode=mode, domain=domain)
    if provider == 'cloudflare':
        account, target = cloudflare_pages.destination(raw)
        return dict(account=account, target=target, mode='preview', branch='seo-hub-preview-' + project['id'][:12])
    raise ValueError('Выберите Vercel или Cloudflare Pages.')


def prepare_files(provider, project, directory, details):
    if provider == 'vercel':
        files = publishing.deployment_files(project, directory, details['mode'] == 'production')
        contents = {entry['file']: entry['data'].encode('ascii') for entry in files}
    else:
        source = cloudflare_pages.files_for(project, directory)
        files = {}
        remaining = cloudflare_pages.MAX_TOTAL
        for name, value in source.items():
            allowed = min(remaining, cloudflare_pages.MAX_FILE)
            if isinstance(value, Path):
                with value.open('rb') as stream:
                    value = stream.read(allowed + 1)
            if len(value) > allowed:
                raise ValueError('Превышен лимит размера файлов для Cloudflare Pages.')
            remaining -= len(value)
            files[name] = value
        contents = files
    manifest = sorted((name, sha256(data).hexdigest()) for name, data in contents.items())
    fingerprint = sha256(json.dumps(manifest, separators=(',', ':')).encode()).hexdigest()
    return files, fingerprint


class Scheduler:
    def __init__(self, store, *, clock=time):
        self.store = store
        self.clock = clock
        self.credentials = Credentials()
        self.owner = uuid4().hex

    def plan(self, raw):
        project = selected_project(self.store, raw)
        if project['revision'] != raw.get('revision') or type(raw.get('revision')) is not int:
            raise Conflict('Откройте актуальную ревизию сайта перед подготовкой публикации.')
        due = raw.get('due')
        if type(due) is not int or not self.clock() < due <= 253402300799:
            raise ValueError('Укажите будущее время отправки.')
        provider = raw.get('provider')
        details = target_details(provider, project, raw)
        _, fingerprint = prepare_files(provider, project, self.store.assets, details)
        report = audit_project(project, self.store.assets)
        checks = {key: report[key] for key in ('seo', 'mobile', 'total')}
        checks['content'] = len(editorial.review(project)['warnings'])
        ident = uuid4().hex
        with self.store.connect() as db:
            db.execute('''INSERT INTO scheduled_publications(id,studio_id,revision,provider,due,target,fingerprint,
                pages,preflight,check_after_publish,state) VALUES (?,?,?,?,?,?,?,?,?,?,'planned')''',
                (ident, project['id'], project['revision'], provider, due, json.dumps(details, sort_keys=True),
                 fingerprint, report['pages'], json.dumps(checks), int(raw.get('check_after_publish') is True)))
            return visible(get_job(db, project['id'], ident))

    def confirm(self, raw):
        if raw.get('confirmed') is not True:
            raise ValueError('Подтвердите ревизию, назначение и время публикации.')
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = get_job(db, raw.get('id'), raw.get('schedule'))
            if row['state'] == 'waiting':
                return visible(row)
            if row['state'] != 'planned':
                raise Conflict('Для новой отправки подготовьте новый план.')
            if row['due'] <= self.clock():
                raise Conflict('Время плана прошло. Подготовьте новый план.')
            if not self.current_revision(db, row):
                raise Conflict('Ревизия изменилась. Подготовьте новый план публикации.')
            token = publishing.access_token(raw) if row['provider'] == 'vercel' else cloudflare_pages.token_from(raw)
            try:
                credential = self.credentials.put(row, token)
            except OSError as exc:
                raise ValueError('Windows не удалось защитить токен для расписания.') from exc
            db.execute("UPDATE scheduled_publications SET state='waiting',credential=?,credential_owner=? WHERE id=?",
                       (credential, self.owner if credential is None else None, row['id']))
            return visible(get_job(db, row['studio_id'], row['id']))

    @staticmethod
    def current_revision(db, row):
        project = db.execute('SELECT revision FROM projects WHERE id=?', (row['studio_id'],)).fetchone()
        return project is not None and project['revision'] == row['revision']

    def cancel(self, raw):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = get_job(db, raw.get('id'), raw.get('schedule'))
            if row['state'] == 'cancelled':
                return visible(row)
            if row['state'] not in CANCELLABLE:
                raise Conflict('Эта отправка уже началась или завершилась.')
            db.execute("""UPDATE scheduled_publications SET state='cancelled',credential=NULL,credential_owner=NULL,
                          lease=NULL,lease_until=NULL WHERE id=?""", (row['id'],))
            saved = visible(get_job(db, row['studio_id'], row['id']))
        self.credentials.discard(row['id'])
        return saved

    def history(self, raw):
        project = selected_project(self.store, raw)
        provider = raw.get('provider')
        if provider not in ('vercel', 'cloudflare'):
            raise ValueError('Выберите Vercel или Cloudflare Pages.')
        with self.store.connect() as db:
            rows = db.execute('''SELECT * FROM scheduled_publications WHERE studio_id=? AND provider=?
                ORDER BY due DESC,rowid DESC''', (project['id'], provider))
            return {'jobs': [visible(row) for row in rows], 'protected_credentials': os.name == 'nt'}

    def claim(self):
        now = int(self.clock())
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            expired = db.execute('''UPDATE scheduled_publications SET
                state=CASE WHEN state='sending' THEN 'unknown' ELSE 'missed' END,
                message=CASE WHEN state='sending' THEN 'Проверьте историю деплоев у площадки перед повтором.'
                             ELSE 'Время отправки прошло.' END,
                credential=NULL,credential_owner=NULL,lease=NULL,lease_until=NULL
                WHERE (state='waiting' AND due<=?) OR (state='planned' AND due<=?)
                OR (state IN ('checking','sending') AND lease_until<=?)
                RETURNING id''', (now - RUN_WINDOW, now, now)).fetchall()
            row = db.execute('''UPDATE scheduled_publications SET state='checking',lease=?,lease_until=?
                WHERE id=(SELECT id FROM scheduled_publications WHERE state='waiting' AND due<=?
                          AND (credential_owner IS NULL OR credential_owner=?) ORDER BY due,rowid LIMIT 1)
                RETURNING *''', (uuid4().hex, now + LEASE_SECONDS, now, self.owner)).fetchone()
        for record in expired:
            self.credentials.discard(record['id'])
        return row

    def begin_send(self, row):
        now = int(self.clock())
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = get_job(db, row['studio_id'], row['id'])
            if current['state'] != 'checking' or current['lease'] != row['lease']:
                raise Abandoned
            if now >= row['due'] + RUN_WINDOW:
                raise MissedDeadline('Время отправки прошло.')
            if not self.current_revision(db, row):
                raise Conflict('Сохранённая ревизия изменилась.')
            db.execute("""UPDATE scheduled_publications SET state='sending',lease_until=?,credential=NULL,
                          credential_owner=NULL WHERE id=?""",
                       (now + LEASE_SECONDS, row['id']))
        self.credentials.discard(row['id'])

    def finish(self, row, state, message='', *, project=None, result=None):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = get_job(db, row['studio_id'], row['id'])
            if current['lease'] != row['lease']:
                return
            deployment = ''
            if result is not None:
                details = json.loads(row['target'])
                if row['provider'] == 'vercel':
                    saved = publishing.record(db, project, result, details['target'], details['team'])
                else:
                    saved = cloudflare_pages.record(db, project, result)
                deployment = saved['id']
                if row['check_after_publish']:
                    deployment_checks.schedule(db, row['provider'], saved)
            db.execute('''UPDATE scheduled_publications SET state=?,message=?,deployment=?,credential=NULL,
                credential_owner=NULL,lease=NULL,lease_until=NULL WHERE id=?''', (state, message, deployment, row['id']))
        self.credentials.discard(row['id'])

    def execute(self, row):
        sending = False

        def start_send():
            nonlocal sending
            self.begin_send(row)
            sending = True

        try:
            token = self.credentials.get(row)
        except (OSError, UnicodeError):
            token = ''
        if not token:
            self.finish(row, 'needs_token', 'Токен недоступен. Подготовьте и подтвердите новый план.')
            return
        try:
            project = self.store.get(row['studio_id'])
            if project['revision'] != row['revision']:
                raise Conflict('Сохранённая ревизия изменилась.')
            details = json.loads(row['target'])
            files, fingerprint = prepare_files(row['provider'], project, self.store.assets, details)
            if fingerprint != row['fingerprint']:
                raise Conflict('Файлы сборки изменились. Подготовьте новый план.')
            if row['provider'] == 'vercel':
                target, team, domain = details['target'], details['team'], details['domain']
                name = publishing.verify_target(token, team, target, domain)
                start_send()
                result = publishing.submit(token, team, target, name, details['mode'], domain, files)
            else:
                account, target = details['account'], details['target']
                branch = cloudflare_pages.verify_preview(project['id'], account, target, token)
                if branch != details['branch']:
                    raise Conflict('Назначение Preview изменилось. Подготовьте новый план.')
                result = cloudflare_pages.send_preview(account, target, branch, token, files, before_submit=start_send)
        except Abandoned:
            return
        except Conflict as exc:
            self.finish(row, 'stale', str(exc))
        except MissedDeadline as exc:
            self.finish(row, 'missed', str(exc))
        except (KeyError, ValueError, OSError) as exc:
            if sending and not isinstance(exc, publishing.Rejected):
                self.finish(row, 'unknown', 'Проверьте историю деплоев у площадки перед повтором.')
            else:
                message = str(exc) if isinstance(exc, ValueError) else 'Сайт или файлы сборки недоступны.'
                self.finish(row, 'failed', message)
        else:
            try:
                self.finish(row, 'sent', project=project, result=result)
            except (KeyError, ValueError):
                self.finish(row, 'unknown', 'Площадка ответила. Проверьте историю деплоев перед повтором.')

    def monitor(self, stop):
        while not stop.is_set():
            try:
                row = self.claim()
                if row:
                    self.execute(row)
                    continue
            except (SQLiteError, OSError):
                logging.getLogger(__name__).exception('Scheduled publication could not update its state')
            stop.wait(1)
