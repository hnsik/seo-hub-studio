"""Public HTML checks for previously recorded hosting deployments."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from html.parser import HTMLParser
import json
import re
from urllib.parse import unquote, urlsplit

import cloudflare_pages
import deployment_manifest
from importer import HTML_TYPES, MAX_BYTES, RedirectOutsideOrigin, fetch_resource
import publishing
from site_health import decode

MAX_PAGES = 10
HISTORY_LIMIT = 10


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS deployment_checks(
        id INTEGER PRIMARY KEY, provider TEXT NOT NULL, deployment TEXT NOT NULL, body TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS checks_by_deployment ON deployment_checks(provider,deployment,id DESC)')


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
        if saved['status'] == 'SUCCESS' and cloudflare_pages.PREVIEW_URL.fullmatch(url):
            result.append(('deployment', url.rstrip('/')))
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


def run(store, data):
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
    report = dict(provider=provider, deployment=saved['id'], revision=saved['revision'],
                  created=datetime.now(UTC).isoformat(), scopes=scopes, page_count=len(pages),
                  checked_count=min(MAX_PAGES, len(pages)), markers=any('marker' in row for row in pages),
                  found_revision=found_revision)
    with store.connect() as db:
        db.execute('INSERT INTO deployment_checks(provider,deployment,body) VALUES (?,?,?)',
                   (provider, saved['id'], json.dumps(report, ensure_ascii=False)))
        db.execute('''DELETE FROM deployment_checks WHERE provider=? AND deployment=? AND id NOT IN (
            SELECT id FROM deployment_checks WHERE provider=? AND deployment=? ORDER BY id DESC LIMIT ?
        )''', (provider, saved['id'], provider, saved['id'], HISTORY_LIMIT))
    return report


def history(db, data):
    provider, saved = deployment(db, data)
    return [json.loads(row['body']) for row in db.execute(
        'SELECT body FROM deployment_checks WHERE provider=? AND deployment=? ORDER BY id DESC LIMIT ?',
        (provider, saved['id'], HISTORY_LIMIT))]
