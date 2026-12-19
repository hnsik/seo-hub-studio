"""Search Console URL inspections and local history for a selected site."""
from datetime import UTC, datetime
import json
import re
from urllib.parse import urlsplit
from uuid import uuid4

from analytics import field, request
from render import external

def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS index_reports(
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL, created TEXT NOT NULL, body TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS index_by_project ON index_reports(project_id,created DESC)')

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

def inspect(raw):
    property_id = field(raw, 'property', 400)
    address = field(raw, 'url', 1800)
    token = field(raw, 'token', 4096)
    if not property_contains(property_id, address):
        raise ValueError('Укажите URL внутри указанного ресурса Search Console.')
    if not re.fullmatch(r'[A-Za-z0-9_~+./=-]{8,4096}', token):
        raise ValueError('Введите OAuth-токен Google с правом чтения Search Console.')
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
    sitemaps = result.get('sitemap', [])
    summary['sitemaps'] = [url[:2000] for url in sitemaps[:20] if isinstance(url, str)] if isinstance(sitemaps, list) else []
    return dict(url=address, property=property_id, report=summary, created=datetime.now(UTC).isoformat())

def save(db, project_id, report):
    db.execute('INSERT INTO index_reports VALUES (?,?,?,?)', (uuid4().hex, project_id, report['created'],
                                                               json.dumps(report, ensure_ascii=False)))
    db.execute('''DELETE FROM index_reports WHERE project_id=? AND id NOT IN (
                  SELECT id FROM index_reports WHERE project_id=? ORDER BY created DESC, rowid DESC LIMIT 50
                  )''', (project_id, project_id))
    return report

def history(db, project_id):
    return [json.loads(row['body']) for row in db.execute(
        'SELECT body FROM index_reports WHERE project_id=? ORDER BY created DESC, rowid DESC LIMIT 50', (project_id,))]
