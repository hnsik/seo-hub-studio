"""Search Console URL inspections and local history for a selected site."""
from datetime import UTC, datetime, timedelta
import json
import re
from urllib.parse import urlsplit
from uuid import uuid4

from analytics import field, request
from render import canonical, external, indexable
from storage import Conflict

def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS index_reports(
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL, created TEXT NOT NULL, body TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS index_by_project ON index_reports(project_id,created DESC)')

    db.execute('''CREATE TABLE IF NOT EXISTS index_failures(
        project_id TEXT NOT NULL, property_id TEXT NOT NULL, url TEXT NOT NULL, created TEXT NOT NULL,
        cause TEXT NOT NULL, PRIMARY KEY(project_id,property_id,url)
    )''')


def property_contains(property_id, url):
    if not external(url):
        return False
    address = urlsplit(url)
    if address.fragment or not address.hostname:
        return False
    if property_id.startswith('sc-domain:'):
        suffix = property_id.removeprefix('sc-domain:').lower()
        if not re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+', suffix):
            return False
        host = address.hostname.lower()
        return host == suffix or host.endswith('.' + suffix)
    if not external(property_id):
        return False
    site = urlsplit(property_id)
    prefix = site.path or '/'
    return (not site.query and not site.fragment and site.scheme == address.scheme
            and site.netloc.lower() == address.netloc.lower() and prefix.endswith('/')
            and (address.path or '/').startswith(prefix))

def parameters(raw):
    property_id = field(raw, 'property', 400)
    address = field(raw, 'url', 1800)
    token = field(raw, 'token', 4096)
    if not property_contains(property_id, address):
        raise ValueError('Укажите URL внутри указанного ресурса Search Console.')
    if not re.fullmatch(r'[A-Za-z0-9_~+./=-]{8,4096}', token):
        raise ValueError('Введите OAuth-токен Google с правом чтения Search Console.')
    return property_id, address, token


def inspect(raw):
    return inspect_url(*parameters(raw))


def inspect_url(property_id, address, token):
    data = request('google', '/v1/urlInspection/index:inspect', token, {
        'inspectionUrl': address, 'siteUrl': property_id, 'languageCode': 'ru-RU',
    }, inspection=True)
    response = data.get('inspectionResult')
    if not isinstance(response, dict) or not isinstance(response.get('indexStatusResult'), dict):
        raise ValueError('Google не вернул сведения о состоянии индекса.')
    result = response['indexStatusResult']
    keys = ('verdict', 'coverageState', 'indexingState', 'robotsTxtState', 'pageFetchState',
            'lastCrawlTime', 'googleCanonical', 'userCanonical', 'crawledAs')
    summary = {key: result[key][:2000] for key in keys if isinstance(result.get(key), str)}
    if not any(summary.get(key) for key in keys[:5]):
        raise ValueError('В ответе Search Console отсутствуют сведения о статусе индексации.')
    sitemaps = result.get('sitemap', [])
    summary['sitemaps'] = [url[:2000] for url in sitemaps[:20] if isinstance(url, str)] if isinstance(sitemaps, list) else []
    return dict(url=address, property=property_id, report=summary, created=datetime.now(UTC).isoformat())

def save(db, project_id, report):
    db.execute('INSERT INTO index_reports VALUES (?,?,?,?)', (uuid4().hex, project_id, report['created'],
                                                               json.dumps(report, ensure_ascii=False)))
    db.execute('''DELETE FROM index_reports WHERE project_id=? AND id NOT IN (
                  SELECT id FROM index_reports WHERE project_id=? ORDER BY created DESC, rowid DESC LIMIT 250
                  )''', (project_id, project_id))
    return report

def history(db, project_id, *, limit=50):
    return [json.loads(row['body']) for row in db.execute(
        'SELECT body FROM index_reports WHERE project_id=? ORDER BY created DESC, rowid DESC LIMIT ?', (project_id, limit))]


CAUSES = {
    'authorization': 'Нет доступа к ресурсу',
    'not_found': 'Ресурс не найден',
    'rate_limit': 'Превышена частота запросов',
    'quota_exhausted': 'Квота исчерпана',
    'http_error': 'Ошибка ответа сервиса',
    'unavailable': 'Сервис недоступен',
    'invalid_response': 'Нет сведений о состоянии индекса',
}
FIELDS = {
    'verdict': ('Оценка Google', {'PASS'}),
    'indexingState': ('Индексирование', {'INDEXING_ALLOWED'}),
    'robotsTxtState': ('Доступ в robots.txt', {'ALLOWED'}),
    'pageFetchState': ('Загрузка страницы', {'SUCCESSFUL'}),
    'googleCanonical': ('Canonical Google', set()),
    'userCanonical': ('Указанный canonical', set()),
}


def pages(site):
    base = canonical(site)
    for page in [site, *site.get('pages', [])]:
        slug = page.get('slug', '')
        filename = slug + '.html' if slug else 'index.html'
        yield dict(page=filename, url=base + (filename if slug else '') if base else '',
                   enabled=indexable(page))


def context(db, store, raw):
    site = store.get_in_transaction(db, field(raw, 'id'))
    if type(raw.get('revision')) is not int or site['revision'] != raw['revision']:
        raise Conflict('Проект изменился. Откройте монитор индекса заново.')
    return site


def run(store, raw):
    """Keep provider errors separate. Only successful inspections enter the index history."""
    property_id, address, token = parameters(raw)
    with store.connect() as db:
        if 'revision' in raw:
            site = context(db, store, raw)
        else:
            site = store.get_in_transaction(db, field(raw, 'id'))
        if 'page' in raw and ('revision' not in raw or not any(
                row['page'] == raw['page'] and row['url'] == address and row['enabled'] for row in pages(site))):
            raise ValueError('Выберите индексируемую страницу текущего проекта.')
    key = (site['id'], property_id, address)
    try:
        result = inspect_url(property_id, address, token)
    except ValueError as error:
        cause = getattr(error, 'code', 'invalid_response')
        with store.connect() as db:
            db.execute('INSERT OR REPLACE INTO index_failures VALUES (?,?,?,?,?)',
                       (*key, datetime.now(UTC).isoformat(), cause if cause in CAUSES else 'invalid_response'))
            db.execute('''DELETE FROM index_failures WHERE rowid IN (
                          SELECT rowid FROM index_failures WHERE project_id=?
                          ORDER BY created DESC, rowid DESC LIMIT -1 OFFSET 100)''', (site['id'],))
        raise
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if 'revision' in raw:
            context(db, store, raw)
        db.execute('DELETE FROM index_failures WHERE project_id=? AND property_id=? AND url=? AND created<=?',
                   (*key, result['created']))
        return save(db, site['id'], result)


def readings(report, url):
    """Missing evidence is not a successful check."""
    values = {}
    for key, (_, good) in FIELDS.items():
        value = report.get(key)
        if not value or value.endswith('UNSPECIFIED') or value == 'NEUTRAL':
            continue
        approved = value in good if good else value == url
        values[key] = None if approved else value
    return values


def compare(row, records, now):
    current = records[0] if records else {}
    prior = records[1] if len(records) > 1 else {}
    observed = current.get('created', '')
    try:
        age = now - datetime.fromisoformat(observed)
        stale = age < timedelta(0) or age >= timedelta(days=7)
    except (ValueError, TypeError, OverflowError):
        stale = bool(current)
    previous = readings(prior.get('report', {}), row['url'])
    latest = current.get('report', {})
    values = readings(latest, row['url'])
    differences = []
    for key, (name, _) in FIELDS.items():
        before, after = previous.get(key), values.get(key)
        if not before and not after:
            continue
        if key not in values:
            state = 'unknown'
        elif key not in previous:
            state = 'observed'
        elif before == after:
            state = 'ongoing'
        elif before is None:
            state = 'new'
        elif after is None:
            state = 'resolved'
        else:
            state = 'changed'
        differences.append(dict(field=key, label=name, state=state, before=before, after=after))
    return dict(**row, created=observed, previous=prior.get('created', ''), stale=stale,
                verdict=latest.get('verdict', ''), coverage=latest.get('coverageState', ''),
                issues=differences)


def monitor(store, raw):
    """Compare two snapshots of each exact URL in the selected Search Console property."""
    now = datetime.now(UTC)
    with store.connect() as db:
        db.execute('BEGIN')
        site = context(db, store, raw)
        scope = field(raw, 'property', 400) or canonical(site)
        grouped = {}
        for item in history(db, site['id'], limit=250):
            if item.get('property') == scope:
                grouped.setdefault(item['url'], []).append(item)
        errors = {row['url']: dict(created=row['created'], message=CAUSES[row['cause']])
                  for row in db.execute('SELECT * FROM index_failures WHERE project_id=? AND property_id=?',
                                        (site['id'], scope))}
    rows = []
    for page in pages(site):
        url = page['url']
        value = compare(page, grouped.get(url, []), now)
        value['eligible'] = bool(url and page['enabled'] and property_contains(scope, url))
        failure = errors.get(url)
        value['failure'] = failure if failure and failure['created'] > value['created'] else None
        rows.append(value)
    return dict(revision=site['revision'], property=scope, pages=rows)
