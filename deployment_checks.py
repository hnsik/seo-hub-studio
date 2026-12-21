"""Public HTML checks for previously recorded hosting deployments."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from html.parser import HTMLParser
import json
import logging
import re
from sqlite3 import Error as SQLiteError
from time import time
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import cloudflare_pages
import deployment_manifest
from importer import HTML_TYPES, MAX_BYTES, RedirectOutsideOrigin, fetch_resource
import publishing
from site_health import decode

MAX_PAGES = 10
HISTORY_LIMIT = 10
CHECK_INTERVAL = 2
LEASE_SECONDS = 180


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS deployment_checks(
        id INTEGER PRIMARY KEY, provider TEXT NOT NULL, deployment TEXT NOT NULL, body TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS checks_by_deployment ON deployment_checks(provider,deployment,id DESC)')
    db.execute('''CREATE TABLE IF NOT EXISTS deployment_check_queue(
        provider TEXT NOT NULL, deployment TEXT NOT NULL, studio_id TEXT NOT NULL,
        state TEXT NOT NULL, due INTEGER, lease TEXT, lease_until INTEGER,
        PRIMARY KEY(provider,deployment)
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS deployment_checks_due ON deployment_check_queue(state,due)')


def deployment(db, data):
    provider, project, ident = data.get('provider'), data.get('id'), data.get('deployment')
    if not all(isinstance(value, str) for value in (provider, project, ident)):
        raise ValueError('Выберите сохранённый деплой.')
    if provider == 'vercel':
        return provider, publishing.get_deployment(db, project, ident)
    if provider == 'cloudflare':
        return provider, cloudflare_pages.get(db, project, ident)
    raise ValueError('Выберите Vercel или Cloudflare Pages.')


def public_origins(provider, saved):
    result = []
    url = saved['url']
    if provider == 'cloudflare':
        if saved['status'] == 'SUCCESS':
            if cloudflare_pages.PREVIEW_URL.fullmatch(url):
                result.append(('deployment', url.rstrip('/')))
            domain = saved.get('domain', '')
            if saved.get('mode') == 'production' and re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+', domain):
                result.append(('domain', 'https://' + domain))
    elif saved['status'] == 'READY':
        parts = urlsplit(url)
        if (parts.scheme == 'https' and publishing.DEPLOY_HOST.fullmatch(parts.netloc)
            and parts.path in ('', '/') and not parts.query and not parts.fragment):
            result.append(('deployment', 'https://' + parts.netloc))
        domain = saved.get('domain', '')
        if saved.get('mode') == 'production' and re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+', domain):
            result.append(('domain', 'https://' + domain))
    if not result:
        raise ValueError('Проверка доступна для готового деплоя с сохранённым публичным адресом.')
    return result


class RevisionMeta(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values = []

    def handle_starttag(self, tag, attrs):
        if tag == 'meta':
            values = dict(attrs)
            if (values.get('name') or '').casefold() == deployment_manifest.META_NAME:
                self.values.append(values.get('content'))


def route(path):
    stem = unquote(path).rstrip('/').removesuffix('.html')
    return '/' if stem in ('', '/index') else stem


def check_page(origin, page):
    address = origin + page['path']
    row = dict(path=page['path'], url=address, chain=[])
    try:
        raw, final, charset = fetch_resource(address, HTML_TYPES, MAX_BYTES, time_limit=7,
                                             status_chain=row['chain'], same_origin=True)
    except RedirectOutsideOrigin as error:
        return dict(row, state='redirect', message=str(error))
    except ValueError as error:
        code = row['chain'][-1] if row['chain'] else None
        state = 'protected' if code in (401, 403) else 'missing' if code in (404, 410) else 'unknown'
        return dict(row, state=state, message=str(error))
    final_path = urlsplit(final).path
    if route(final_path) != route(page['path']):
        return dict(row, state='unexpected', final_path=final_path, message='Ответ получен для другого пути.')
    if 'marker' not in page:
        return dict(row, state='reachable', final_path=final_path)
    parser = RevisionMeta()
    parser.feed(decode(raw, charset))
    if parser.values != [page['marker']]:
        return dict(row, state='unexpected', final_path=final_path, message='Маркер страницы не совпадает с сохранённой ревизией.')
    return dict(row, state='verified', final_path=final_path)


def evaluate(store, data):
    with store.connect() as db:
        provider, saved = deployment(db, data)
        pages = deployment_manifest.load(db, provider, saved['id'])
    origins = public_origins(provider, saved)
    found_revision = True
    if pages is None:
        try:
            snapshot = store.snapshot(saved['studio_id'], saved['revision'], include_current=True)
        except KeyError:
            snapshot = {}
            found_revision = False
        pages = deployment_manifest.pages(snapshot)
    scopes = []
    with ThreadPoolExecutor(max_workers=4) as worker:
        for kind, origin in origins:
            results = list(worker.map(lambda page: check_page(origin, page), pages[:MAX_PAGES]))
            scopes.append(dict(kind=kind, origin=origin, counts=dict(Counter(row['state'] for row in results)), rows=results))
    return dict(provider=provider, deployment=saved['id'], revision=saved['revision'],
                created=datetime.now(UTC).isoformat(), scopes=scopes, page_count=len(pages),
                checked_count=min(MAX_PAGES, len(pages)), markers=any('marker' in row for row in pages),
                found_revision=found_revision)


def save_report(db, report):
    provider, ident = report['provider'], report['deployment']
    db.execute('INSERT INTO deployment_checks(provider,deployment,body) VALUES (?,?,?)',
               (provider, ident, json.dumps(report, ensure_ascii=False)))
    db.execute('''DELETE FROM deployment_checks WHERE provider=? AND deployment=? AND id NOT IN (
        SELECT id FROM deployment_checks WHERE provider=? AND deployment=? ORDER BY id DESC LIMIT ?
    )''', (provider, ident, provider, ident, HISTORY_LIMIT))


def run(store, data):
    report = evaluate(store, data)
    with store.connect() as db:
        save_report(db, report)
    return report


def schedule(db, provider, saved):
    db.execute('''INSERT INTO deployment_check_queue(provider,deployment,studio_id,state) VALUES (?,?,?,'waiting')
                  ON CONFLICT(provider,deployment) DO NOTHING''', (provider, saved['id'], saved['studio_id']))
    activate(db, provider, saved)


def activate(db, provider, saved):
    final = cloudflare_pages.DONE if provider == 'cloudflare' else publishing.FINAL_STATES
    if saved['status'] not in final:
        return
    try:
        public_origins(provider, saved)
        state, due = 'queued', int(time())
    except ValueError:
        state, due = 'unavailable', None
    db.execute('''UPDATE deployment_check_queue SET state=?,due=?
                  WHERE provider=? AND deployment=? AND studio_id=? AND state='waiting' ''',
               (state, due, provider, saved['id'], saved['studio_id']))


def claim(store, now):
    with store.connect() as db:
        row = db.execute('''UPDATE deployment_check_queue SET state='checking',lease=?,lease_until=?
            WHERE rowid=(SELECT rowid FROM deployment_check_queue
                WHERE state IN ('queued','checking') AND due<=? AND (lease_until IS NULL OR lease_until<=?)
                AND studio_id IN (SELECT id FROM projects)
                ORDER BY due,rowid LIMIT 1)
            RETURNING provider,deployment,studio_id AS id,lease''', (uuid4().hex, now + LEASE_SECONDS, now, now)).fetchone()
    return dict(row) if row else None


def complete(store, job, report):
    with store.connect() as db:
        updated = db.execute('''UPDATE deployment_check_queue SET state=?,due=NULL,lease=NULL,lease_until=NULL
            WHERE provider=? AND deployment=? AND lease=?''',
            ('complete' if report else 'unavailable', job['provider'], job['deployment'], job['lease'])).rowcount
        if updated and report:
            save_report(db, dict(report, source='automatic'))


def monitor(store, stop):
    while not stop.is_set():
        try:
            job = claim(store, int(time()))
            if job:
                try:
                    report = evaluate(store, job)
                except (KeyError, ValueError):
                    report = None
                complete(store, job, report)
                continue
        except (SQLiteError, OSError):
            logging.getLogger(__name__).exception('Automatic deployment check did not complete')
        stop.wait(CHECK_INTERVAL)


def history(db, data):
    provider, saved = deployment(db, data)
    reports = [json.loads(row['body']) for row in db.execute(
        'SELECT body FROM deployment_checks WHERE provider=? AND deployment=? ORDER BY id DESC LIMIT ?',
        (provider, saved['id'], HISTORY_LIMIT))]
    if data.get('include_automatic') is True:
        queued = db.execute('SELECT state FROM deployment_check_queue WHERE provider=? AND deployment=? AND studio_id=?',
                            (provider, saved['id'], saved['studio_id'])).fetchone()
        return {'reports': reports, 'automatic': queued['state'] if queued else ''}
    return reports
