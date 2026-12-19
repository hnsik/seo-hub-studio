"""Bounded HTTPS/HTML and indexability checks for an explicitly supplied URL."""
from datetime import UTC, datetime, timedelta
import json
from ssl import SSLCertVerificationError, cert_time_to_seconds
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser
from uuid import uuid4
from xml.etree import ElementTree

from competitors import summarize
from importer import HTML_TYPES, detect_noindex, fetch_resource
from render import external

XML_TYPES = {'application/xml', 'text/xml', 'application/octet-stream', 'text/plain'}
ROBOTS_TYPES = {'text/plain', 'application/octet-stream'}
CERTIFICATE_WARNING_DAYS = 30
CERTIFICATE_ERRORS = {
    9: 'not_yet_valid',
    10: 'expired',
    62: 'hostname_mismatch',
    64: 'hostname_mismatch',
}

def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS health_reports(
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL, created TEXT NOT NULL, body TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS health_by_project ON health_reports(project_id,created DESC)')

def decode(payload, encoding):
    try:
        return payload.decode(encoding, errors='replace')
    except (LookupError, UnicodeError):
        return payload.decode('utf-8', errors='replace')

def validate_url(url):
    if not isinstance(url, str) or len(url) > 1800:
        raise ValueError('Некорректный URL.')
    url = url.strip()
    if not external(url) or urlsplit(url).fragment:
        raise ValueError('Введите публичный HTTP(S)-адрес без фрагмента.')
    return url


def certificate_expiration(value):
    if value:
        try:
            return datetime.fromtimestamp(cert_time_to_seconds(value), UTC).isoformat()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def certificate_checks(observation):
    result = []
    for host, evidence in observation.get('certificates', {}).items():
        code = evidence.get('verify_code')
        state = 'valid' if code is None else CERTIFICATE_ERRORS.get(code, 'invalid')
        matches = True if code is None else False if state == 'hostname_mismatch' else None
        result.append(dict(host=host, state=state, matches_host=matches,
                           expires=certificate_expiration(evidence.get('expires'))))
    final = urlsplit(observation.get('url', ''))
    if final.scheme == 'http' and observation.get('status') not in (301, 302, 303, 307, 308):
        result.append(dict(host=final.hostname, state='http', matches_host=None, expires=None))
    return result


def certificate_notice(check, now):
    if check['state'] != 'valid':
        return check['state']
    if not check['expires']:
        return None
    expires = datetime.fromisoformat(check['expires'])
    if expires <= now:
        return 'elapsed'
    if expires <= now + timedelta(days=CERTIFICATE_WARNING_DAYS):
        return 'expiring'
    return None


def capture(url):
    url = validate_url(url)
    seen = {'certificates': {}}
    output = dict(requested=url, url=url, http=None, headers_ms=None, tls_expires=None,
                  tls_failed=False, error='', findings=[], robots=None, sitemap=None)
    try:
        payload, final, charset = fetch_resource(url, HTML_TYPES, 1_500_000, time_limit=10, observation=seen)
    except ValueError as exc:
        output.update(url=seen.get('url', url), http=seen.get('status'), headers_ms=seen.get('headers_ms'),
                      tls_failed=isinstance(exc.__cause__, SSLCertVerificationError), error=str(exc),
                      tls=certificate_checks(seen), tls_expires=certificate_expiration(seen.get('expires')))
        return output

    output.update(url=final, http=seen.get('status'), headers_ms=seen.get('headers_ms'),
                  tls=certificate_checks(seen), tls_expires=certificate_expiration(seen.get('expires')))
    details = summarize(decode(payload, charset), final)
    findings = output['findings']
    if detect_noindex(details['robots'] + ',' + seen.get('robots', '')):
        findings.append('В HTML или HTTP-заголовке обнаружен noindex.')
    if not details['canonical']:
        findings.append('На странице отсутствует корректный canonical.')
    elif details['canonical'] != final:
        findings.append('Canonical указывает на другой URL. Проверьте, ожидаемо ли это.')
    if not details['title']:
        findings.append('В статическом HTML отсутствует title.')
    if urlsplit(final).scheme != 'https':
        findings.append('Итоговый адрес использует HTTP.')
    origin_parts = urlsplit(final)
    origin = origin_parts.scheme + '://' + origin_parts.netloc
    output['robots'], sitemap = robots_check(origin, final)
    if output['robots'] == 'blocked':
        findings.append('Базовая проверка robots.txt обнаружила запрет обхода.')
    output['sitemap'] = sitemap_check(origin, sitemap)
    return output

def robots_check(origin, final):
    evidence = {}
    try:
        payload, url, encoding = fetch_resource(origin + '/robots.txt', ROBOTS_TYPES, 128_000, 6, evidence)
    except ValueError:
        return ('missing' if evidence.get('status') in (404, 410) else 'unknown'), ''
    if urlsplit(url).netloc != urlsplit(origin).netloc:
        return 'unknown', ''
    parser = RobotFileParser()
    parser.set_url(url)
    parser.parse(decode(payload, encoding).splitlines())
    found = next((value for value in parser.site_maps() or [] if external(value)
                  and urlsplit(value).netloc == urlsplit(origin).netloc), '')
    return ('allowed' if parser.can_fetch('Googlebot', final) else 'blocked'), found

def sitemap_check(origin, sitemap):
    evidence = {}
    try:
        payload, _, _ = fetch_resource(sitemap or origin + '/sitemap.xml', XML_TYPES, 384_000, 6, evidence)
    except ValueError:
        return 'missing' if evidence.get('status') in (404, 410) else 'unknown'
    if b'<!doctype' in payload.replace(b'\0', b'').lower():
        return 'unknown'
    try:
        root = ElementTree.fromstring(payload)
    except (ElementTree.ParseError, ValueError):
        return 'invalid'
    return 'present' if root.tag.rsplit('}', 1)[-1] in {'urlset', 'sitemapindex'} else 'invalid'

def save(db, project_id, report):
    result = dict(report, created=datetime.now(UTC).isoformat())
    db.execute('INSERT INTO health_reports VALUES(?,?,?,?)',
               (uuid4().hex, project_id, result['created'], json.dumps(result, ensure_ascii=False)))
    db.execute('''DELETE FROM health_reports WHERE project_id=? AND id NOT IN (
                  SELECT id FROM health_reports WHERE project_id=? ORDER BY created DESC, rowid DESC LIMIT 50
                  )''', (project_id, project_id))
    return result

def history(db, project_id):
    return [json.loads(row['body']) for row in db.execute(
        'SELECT body FROM health_reports WHERE project_id=? ORDER BY created DESC, rowid DESC LIMIT 50', (project_id,))]


def certificate_notifications(db, now=None):
    clock = datetime.now(UTC) if now is None else now
    seen_hosts = set()
    seen_urls = set()
    notifications = []
    for row in db.execute('''SELECT health_reports.project_id, projects.name, health_reports.created,
               json_extract(health_reports.body, '$.requested') AS requested,
               json_extract(health_reports.body, '$.tls') AS checks
        FROM health_reports JOIN projects ON projects.id=health_reports.project_id
        WHERE json_array_length(health_reports.body, '$.tls')>0
        ORDER BY health_reports.created DESC, health_reports.rowid DESC'''):
        url_key = row['project_id'], row['requested']
        if url_key in seen_urls:
            continue
        seen_urls.add(url_key)
        for check in json.loads(row['checks']):
            key = row['project_id'], check['host'], check['state'] == 'http'
            if key in seen_hosts:
                continue
            seen_hosts.add(key)
            state = certificate_notice(check, clock)
            if state:
                notifications.append(dict(check, state=state, project=row['name'], created=row['created']))
    return notifications
