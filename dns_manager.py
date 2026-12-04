"""Preview and confirm scoped Cloudflare DNS changes with local recovery history."""
from datetime import UTC, datetime
import json
import re
from time import time
from urllib.parse import urlencode
from uuid import uuid4

import cloudflare_api
from dns_diagnostics import RECORD_TYPES, dns_name, record_content
from domain_expiration import normalize_domain
from storage import Conflict

PLAN_SECONDS = 600
CHECK_SECONDS = 180
SEND_SECONDS = 90
PAGE_SIZE = 300
IDENTIFIER = re.compile(r'[a-fA-F0-9]{32}')
TXT_STRINGS = re.compile(r'"(?:[^"\\]|\\.)*"(?: +"(?:[^"\\]|\\.)*")*')


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS dns_changes(
        id TEXT PRIMARY KEY, project TEXT NOT NULL, revision INTEGER NOT NULL,
        zone_id TEXT NOT NULL, zone TEXT NOT NULL, name TEXT NOT NULL, operation TEXT NOT NULL,
        record_id TEXT NOT NULL, snapshot TEXT NOT NULL, proposal TEXT NOT NULL,
        created INTEGER NOT NULL, state TEXT NOT NULL, lease_until INTEGER, detail TEXT NOT NULL DEFAULT ''
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS dns_changes_by_project ON dns_changes(project,created DESC)')
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS dns_active_owner ON dns_changes(zone_id,name)
                  WHERE state IN ('checking','sending')''')


def api(method, path, token, body=None):
    return cloudflare_api.request(method, path, token, body, scope='зону',
                                  missing='Зона или DNS-запись Cloudflare не найдена.',
                                  uncertain='Соединение с DNS API Cloudflare прервано.')


def identifier(value, label):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError(f'Укажите {label} Cloudflare из 32 шестнадцатеричных символов.')
    return value.lower()


def destination(raw):
    zone_id = identifier(raw.get('zone_id'), 'Zone ID')
    zone = normalize_domain(raw.get('zone'))
    name = dns_name(raw.get('name'))
    if name != zone and not name.endswith('.' + zone):
        raise ValueError('Имя DNS должно принадлежать указанной зоне.')
    return zone_id, zone, name


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def snapshot(zone_id, zone, name, token):
    current = api('GET', f'/zones/{zone_id}', token)
    if (not isinstance(current, dict) or current.get('id') != zone_id
            or normalize_domain(current.get('name')) != zone):
        raise ValueError('Cloudflare вернул другую зону.')
    query = urlencode({'name.exact': name, 'per_page': PAGE_SIZE})
    records = api('GET', f'/zones/{zone_id}/dns_records?{query}', token)
    if not isinstance(records, list):
        raise ValueError('Cloudflare вернул неизвестный формат списка DNS.')
    if len(records) >= PAGE_SIZE:
        raise ValueError('Список записей слишком велик для полного снимка выбранного имени.')
    ids = set()
    for record in records:
        if not isinstance(record, dict) or dns_name(record.get('name')) != name:
            raise ValueError('Cloudflare вернул записи другого имени DNS.')
        key = identifier(record.get('id'), 'Record ID')
        if key in ids or not isinstance(record.get('type'), str):
            raise ValueError('Cloudflare вернул противоречивый список DNS.')
        ids.add(key)
    return sorted(records, key=lambda row: row['id'])


def read(raw):
    zone_id, zone, name = destination(raw)
    token = cloudflare_api.token_from(raw, 'DNS Read')
    return dict(zone_id=zone_id, zone=zone, name=name, records=snapshot(zone_id, zone, name, token))


def proposal(raw, name, kind, operation):
    ttl = raw.get('ttl')
    proxied = raw.get('proxied', False)
    if type(ttl) is not int or not (ttl == 1 or 60 <= ttl <= 86400):
        raise ValueError('Допустимый TTL: автоматически или от 60 до 86400 секунд.')
    if type(proxied) is not bool or (proxied and (kind not in ('A', 'AAAA', 'CNAME') or ttl != 1)):
        raise ValueError('Проксирование применимо к A, AAAA и CNAME с автоматическим TTL.')
    content = record_content(kind, raw.get('content'))
    if kind == 'TXT':
        if content.lstrip().startswith('"'):
            content = content.strip()
            if not TXT_STRINGS.fullmatch(content):
                raise ValueError('Закройте кавычки в каждом фрагменте TXT.')
        else:
            content = '"' + content.replace('\\', '\\\\').replace('"', '\\"') + '"'
    if kind == 'CNAME' and content == name:
        raise ValueError('CNAME не может указывать на себя.')
    fields = dict(content=content, ttl=ttl)
    if operation == 'create':
        fields.update(type=kind, name=name)
    if kind in ('A', 'AAAA', 'CNAME'):
        fields['proxied'] = proxied
    if kind == 'MX':
        priority = raw.get('priority')
        if type(priority) is not int or not 0 <= priority <= 65535 or (content == '.' and priority != 0):
            raise ValueError('Введите приоритет MX от 0 до 65535. Для пустого MX используйте 0.')
        fields['priority'] = priority
    return fields


def current_revision(db, project, revision):
    row = db.execute('SELECT revision FROM projects WHERE id=?', (project,)).fetchone()
    return row is not None and row['revision'] == revision


def by_id(db, project, key):
    if not isinstance(key, str) or not IDENTIFIER.fullmatch(key):
        raise ValueError('Укажите идентификатор плана DNS.')
    row = db.execute('SELECT * FROM dns_changes WHERE id=? AND project=?', (key, project)).fetchone()
    if row is None:
        raise KeyError('План изменения DNS не найден.')
    return row


def visible(row, now):
    result = {key: row[key] for key in ('id', 'zone_id', 'zone', 'name', 'operation', 'record_id', 'revision', 'state', 'detail')}
    result.update(before=json.loads(row['snapshot']), proposal=json.loads(row['proposal']),
                  created=datetime.fromtimestamp(row['created'], UTC).isoformat())
    if row['state'] == 'prepared' and now > row['created'] + PLAN_SECONDS:
        result.update(state='expired', detail='Срок подтверждения истёк.')
    if row['state'] in ('checking', 'sending') and now >= row['lease_until']:
        result.update(state='unknown' if row['state'] == 'sending' else 'failed',
                      detail='Операция прервалась. Сверьте записи зоны перед новым планом.')
    return result


def history(db, project, now=None):
    clock = int(time()) if now is None else now
    return [visible(row, clock) for row in db.execute('''SELECT * FROM dns_changes
        WHERE project=? ORDER BY created DESC,rowid DESC LIMIT 30''', (project,))]


def prepare(store, project, raw, now=None):
    revision = raw.get('revision')
    if type(revision) is not int or revision != project['revision']:
        raise Conflict('Откройте актуальную ревизию проекта перед изменением DNS.')
    zone_id, zone, name = destination(raw)
    token = cloudflare_api.token_from(raw, 'DNS Write')
    operation = raw.get('operation')
    if operation not in ('create', 'edit', 'delete'):
        raise ValueError('Выберите действие для DNS-записи.')
    record_id = '' if operation == 'create' else identifier(raw.get('record_id'), 'Record ID')
    records = snapshot(zone_id, zone, name, token)
    existing = next((row for row in records if row['id'].lower() == record_id), None)
    if operation != 'create' and existing is None:
        raise Conflict('Запись исчезла из зоны. Обновите список.')
    kind = existing['type'] if existing else raw.get('type')
    if not isinstance(kind, str) or kind not in RECORD_TYPES:
        raise ValueError('Редактирование поддерживает A, AAAA, CNAME, TXT и MX.')
    changes = {} if operation == 'delete' else proposal(raw, name, kind, operation)
    if operation == 'edit' and all(existing.get(key) == value for key, value in changes.items()):
        raise ValueError('Измените хотя бы одно поле записи.')
    clock = int(time()) if now is None else now
    ident = uuid4().hex
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if not current_revision(db, project['id'], revision):
            raise Conflict('Ревизия проекта изменилась.')
        db.execute('''INSERT INTO dns_changes(
            id,project,revision,zone_id,zone,name,operation,record_id,snapshot,proposal,created,state)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,'prepared')''',
                   (ident, project['id'], revision, zone_id, zone, name, operation, record_id,
                    encoded(records), encoded(changes), clock))
        return visible(by_id(db, project['id'], ident), clock)


def start_check(store, project, key, clock):
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = by_id(db, project, key)
        if row['state'] == 'applied':
            return row
        if row['state'] != 'prepared' or clock > row['created'] + PLAN_SECONDS:
            raise Conflict('Подготовьте новый план после сверки записей Cloudflare.')
        if not current_revision(db, project, row['revision']):
            raise Conflict('Ревизия проекта изменилась. Подготовьте новый план.')
        db.execute('''UPDATE dns_changes SET state=CASE state WHEN 'sending' THEN 'unknown' ELSE 'failed' END,
            detail='Операция прервалась. Сверьте записи зоны перед новым планом.',lease_until=NULL
            WHERE zone_id=? AND name=? AND state IN ('checking','sending') AND lease_until<=?''',
                   (row['zone_id'], row['name'], clock))
        if db.execute('''SELECT 1 FROM dns_changes WHERE zone_id=? AND name=?
                      AND state IN ('checking','sending')''', (row['zone_id'], row['name'])).fetchone():
            raise Conflict('Для этого имени уже выполняется изменение DNS.')
        db.execute("UPDATE dns_changes SET state='checking',lease_until=? WHERE id=?",
                   (clock + CHECK_SECONDS, key))
        return by_id(db, project, key)


def finish(store, row, state, detail, expected, clock):
    with store.connect() as db:
        db.execute('''UPDATE dns_changes SET state=?,detail=?,lease_until=NULL
                      WHERE id=? AND state=? AND lease_until>?''',
                   (state, detail, row['id'], expected, clock))
        return visible(by_id(db, row['project'], row['id']), clock)


def commit(store, project, raw, clock=time):
    if raw.get('confirmed') is not True:
        raise ValueError('Подтвердите просмотр изменений DNS.')
    token = cloudflare_api.token_from(raw, 'DNS Write')
    key = raw.get('plan')
    row = start_check(store, project['id'], key, int(clock()))
    if row['state'] == 'applied':
        return visible(row, int(clock()))
    try:
        actual = snapshot(row['zone_id'], row['zone'], row['name'], token)
        if encoded(actual) != row['snapshot']:
            raise Conflict('Записи Cloudflare изменились. Подготовьте новый план.')
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = by_id(db, row['project'], key)
            now = int(clock())
            if current['state'] != 'checking' or now >= current['lease_until'] or now > row['created'] + PLAN_SECONDS:
                raise Conflict('Время подтверждения истекло. Подготовьте новый план.')
            if not current_revision(db, row['project'], row['revision']):
                raise Conflict('Ревизия проекта изменилась. Подготовьте новый план.')
            db.execute("UPDATE dns_changes SET state='sending',lease_until=? WHERE id=?", (now + SEND_SECONDS, key))
    except (Conflict, ValueError) as exc:
        return finish(store, row, 'conflict' if isinstance(exc, Conflict) else 'failed', str(exc), 'checking', int(clock()))
    path = f"/zones/{row['zone_id']}/dns_records"
    operation = row['operation']
    if operation != 'create':
        path += '/' + row['record_id']
    method = {'create': 'POST', 'edit': 'PATCH', 'delete': 'DELETE'}[operation]
    body = json.loads(row['proposal']) if operation != 'delete' else None
    try:
        result = api(method, path, token, body)
        acknowledged = identifier(result.get('id') if isinstance(result, dict) else None, 'Record ID')
        if operation != 'create' and acknowledged != row['record_id']:
            raise ValueError('Cloudflare вернул другую запись.')
        if operation != 'delete' and dns_name(result.get('name')) != row['name']:
            raise ValueError('Cloudflare вернул другое имя записи.')
    except cloudflare_api.Rejected as exc:
        return finish(store, row, 'failed', str(exc), 'sending', int(clock()))
    except ValueError:
        return finish(store, row, 'unknown', 'Ответ не подтверждён. Сверьте записи Cloudflare перед повтором.',
                      'sending', int(clock()))
    return finish(store, row, 'applied', 'Cloudflare подтвердил изменение DNS.', 'sending', int(clock()))
