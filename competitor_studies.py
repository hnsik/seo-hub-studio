"""User-driven, resumable comparisons. Each explicit step claims at most one URL."""
from datetime import UTC, datetime, timedelta
import json
from urllib.parse import urlsplit
from uuid import uuid4

import backlinks
import competitors
import serp_archive
from render import page_data
from storage import Conflict

LIMIT = 50
LEASE = timedelta(minutes=5)


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS competitor_studies(
                  id TEXT PRIMARY KEY, project TEXT NOT NULL, created TEXT NOT NULL, body TEXT NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS competitor_studies_project ON competitor_studies(project,created DESC)')


def normalized(address):
    if not isinstance(address, str):
        raise ValueError('Проверьте список URL.')
    url = backlinks.address(address.strip())
    if urlsplit(url).port is not None:
        raise ValueError('Разрешены только стандартные порты HTTP и HTTPS.')
    return url


def save(db, study):
    db.execute('UPDATE competitor_studies SET body=? WHERE project=? AND id=?',
               (json.dumps(study, ensure_ascii=False), study['project'], study['id']))


def create(db, project, data):
    if type(data.get('revision')) is not int or project['revision'] != data['revision']:
        raise Conflict('Откройте актуальную версию проекта.')
    slug = data.get('page', '')
    if not isinstance(slug, str):
        raise ValueError('Выберите страницу.')
    page_data(project, slug)
    addresses = data.get('urls')
    if not isinstance(addresses, list) or not 1 <= len(addresses) <= LIMIT:
        raise ValueError('Добавьте от 1 до 50 адресов.')
    urls = dict.fromkeys(normalized(url) for url in addresses)
    context, positions = None, {}
    if data.get('serp'):
        record = serp_archive.detail(db, project['id'], data['serp'])
        for row in record['results']:
            if row['kind'] == 'organic':
                try:
                    positions.setdefault(normalized(row['url']), row['position'])
                except ValueError:
                    continue
        if not urls.keys() <= positions.keys():
            raise ValueError('Выберите органические URL из этого снимка.')
        context = {key: record[key] for key in ('id', 'engine', 'query', 'geo', 'language', 'device', 'day', 'source')}
    options = dict(width=data.get('width', 0), rdap=data.get('rdap') is True, site_files=data.get('site_files') is True)
    if type(options['width']) is not int or options['width'] not in (0, 390, 768, 1366):
        raise ValueError('Выберите ширину снимка.')
    if data.get('styles') is True and options['width']:
        options['styles'] = True
    study = dict(id=uuid4().hex, created=datetime.now(UTC).isoformat(), project=project['id'],
                 revision=project['revision'], page=slug, options=options, serp=context,
                 rows=[dict(url=url, state='pending', position=positions.get(url)) for url in urls])
    db.execute('INSERT INTO competitor_studies VALUES (?,?,?,?)',
               (study['id'], project['id'], study['created'], json.dumps(study, ensure_ascii=False)))
    return study


def listing(db, project):
    rows = db.execute('''SELECT id,created,json_extract(body,'$.page') AS page,
          json_extract(body,'$.serp.query') AS query,json_array_length(body,'$.rows') AS total
          FROM competitor_studies WHERE project=? ORDER BY created DESC,rowid DESC''', (project,))
    return [dict(row) for row in rows]


def load(db, project, ident):
    if not isinstance(ident, str):
        raise ValueError('Выберите исследование.')
    row = db.execute('SELECT body FROM competitor_studies WHERE project=? AND id=?', (project, ident)).fetchone()
    if not row:
        raise KeyError('Исследование не найдено.')
    return json.loads(row['body'])


def result_fields(saved):
    keys = ('address', 'status', 'title', 'words', 'internal', 'external', 'images', 'missing_alt', 'structured',
            'viewport', 'technology', 'download_ms', 'age_days', 'backlinks', 'backlink_day', 'language', 'headings_total')
    image = saved.get('image') or {}
    phone = next((row for row in image.get('profiles', []) if row['width'] == 390), {})
    return dict({key: saved['public'].get(key) for key in keys}, snapshot=saved['snapshot'],
                attempts=image.get('attempts'), image_error=image.get('reason') or image.get('measurement_error'),
                phone_overflow=phone.get('overflow'), phone_small=phone.get('small'),
                phone_targets=phone.get('small_targets'), phone_covered=phone.get('covered'),
                created=saved['created'], changed=saved['changed'], has_previous=saved['has_previous'],
                local_words=saved['local']['words'], screenshot=bool((saved.get('image') or {}).get('width')))


def step(store, project_id, data):
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        project = store.get_in_transaction(db, project_id)
        study = load(db, project_id, data.get('study'))
        if project['revision'] != study['revision']:
            raise Conflict('Версия проекта изменилась. Создайте новое исследование по сохранённому списку.')
        item = next((row for row in study['rows'] if row['state'] in ('pending', 'running')), None)
        if item is None:
            return study
        now = datetime.now(UTC)
        if item['state'] == 'running' and now - datetime.fromisoformat(item['started']) < LEASE:
            raise Conflict('Запрос уже выполняется. После прерывания повторите через пять минут.')
        if data.get('url') != item['url']:
            raise Conflict('Очередь изменилась. Откройте исследование заново.')
        claim = uuid4().hex
        item.update(state='running', started=now.isoformat(), claim=claim)
        save(db, study)
    observation = {}
    try:
        address, report = competitors.capture(project, store.assets, dict(study['options'], page=study['page'],
                                              url=item['url']), observation=observation)
    except (ValueError, TypeError, OSError, RecursionError):
        report = None
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        study = load(db, project_id, study['id'])
        item = next((row for row in study['rows'] if row.get('claim') == claim), None)
        if item is None:
            raise Conflict('Эта попытка уже заменена новой.')
        del item['claim']
        if report is None:
            competitors.record_failure(db, project_id, item['url'], observation.get('status'))
            item.update(state='error', status=observation.get('status'), created=datetime.now(UTC).isoformat())
        else:
            saved = competitors.store_snapshot(db, project_id, address, report)
            item.update(state='ok', **result_fields(saved))
        save(db, study)
    return study
