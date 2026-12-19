"""Read authoritative RDAP expiration dates and derive local reminders."""
from datetime import UTC, datetime
from functools import lru_cache
from ipaddress import ip_address
import json
from math import ceil
import re
from unicodedata import normalize
from urllib.parse import urlsplit

from importer import fetch_resource
from render import external

IANA_REGISTRY = 'https://data.iana.org/rdap/dns.json'
JSON_TYPES = {'application/rdap+json', 'application/json'}
REMINDER_DAYS = (30, 14, 7, 1)
LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')


def normalize_domain(value):
    if isinstance(value, str) and len(value) <= 254:
        supplied = normalize('NFC', value.strip().removesuffix('.')).lower()
        try:
            domain = supplied.encode('idna').decode('ascii')
            if not supplied.isascii() and domain.encode('ascii').decode('idna') != supplied:
                domain = ''
        except UnicodeError:
            domain = ''
        labels = domain.split('.')
        if len(domain) <= 253 and len(labels) >= 2 and all(LABEL.fullmatch(label) for label in labels):
            try:
                ip_address(domain)
            except ValueError:
                if not labels[-1].isdigit():
                    return domain
    raise ValueError('Введите имя зарегистрированного домена без URL или IP.')


def registry_endpoint(value):
    if isinstance(value, str) and len(value) <= 400 and external(value):
        parts = urlsplit(value)
        if parts.scheme == 'https' and not parts.query and not parts.fragment:
            try:
                if parts.port in (None, 443):
                    return value.rstrip('/') + '/'
            except ValueError:
                pass
    return None


@lru_cache(maxsize=1)
def registry(cache_date):
    payload, _, _ = fetch_resource(IANA_REGISTRY, JSON_TYPES, 512_000, time_limit=8, same_origin=True)
    data = json.loads(payload)
    if not isinstance(data, dict) or not isinstance(data.get('services'), list):
        raise ValueError('Не удалось прочитать список RDAP IANA.')
    result = {}
    for row in data['services']:
        if (not isinstance(row, list) or len(row) != 2
                or not isinstance(row[0], list) or not isinstance(row[1], list)):
            continue
        endings, addresses = row
        endpoints = tuple(dict.fromkeys(endpoint for address in addresses if (endpoint := registry_endpoint(address))))
        if endpoints:
            result.update({ending.lower(): endpoints for ending in endings if isinstance(ending, str)})
    if not result:
        raise ValueError('Список RDAP IANA не содержит HTTPS-сервисов.')
    return result


def event_dates(document, action):
    values = set()
    for event in document.get('events') or []:
        if not isinstance(event, dict) or event.get('eventAction') != action:
            continue
        value = event.get('eventDate')
        if isinstance(value, str) and 'T' in value:
            try:
                instant = datetime.fromisoformat(value)
                if instant.tzinfo is not None:
                    values.add(instant.astimezone(UTC).isoformat())
            except (ValueError, OverflowError):
                continue
    return values


def parse_expiration(document, domain):
    if (not isinstance(document, dict) or document.get('objectClassName') != 'domain'
            or normalize_domain(document.get('ldhName') or document.get('unicodeName')) != domain):
        raise ValueError('RDAP вернул данные для другого объекта.')
    values = event_dates(document, 'expiration')
    if len(values) == 1:
        return 'verified', values.pop()
    return ('conflict' if values else 'undisclosed'), None


def lookup(value):
    domain = normalize_domain(value)
    checked = datetime.now(UTC)
    report = dict(domain=domain, checked=checked.isoformat(), source='', expiration=None, status='unavailable')
    try:
        services = registry(checked.date())
    except ValueError:
        return report, None
    endings = domain.split('.')[1:]
    endpoints = next((services['.'.join(endings[index:])] for index in range(len(endings))
                      if '.'.join(endings[index:]) in services), ())
    if not endpoints:
        return dict(report, status='unsupported'), None
    for endpoint in endpoints[:2]:
        url = endpoint + 'domain/' + domain
        evidence = {}
        try:
            payload, source, _ = fetch_resource(url, JSON_TYPES, 384_000, time_limit=8,
                                                observation=evidence, same_origin=True)
        except ValueError:
            if evidence.get('status') == 404:
                return dict(report, status='not_found', source=evidence.get('url', url)), None
            continue
        try:
            document = json.loads(payload)
            status, expiration = parse_expiration(document, domain)
        except (ValueError, TypeError):
            continue
        return dict(report, status=status, expiration=expiration, source=source), document
    return report, None


def inspect(value):
    return lookup(value)[0]


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS domain_registrations(
        project_id TEXT NOT NULL, domain TEXT NOT NULL, checked TEXT NOT NULL, source TEXT NOT NULL,
        expiration TEXT, status TEXT NOT NULL, days TEXT NOT NULL DEFAULT '[30,14,7,1]',
        PRIMARY KEY(project_id, domain)
    )''')


def save(db, project, report):
    if report['status'] == 'unavailable':
        return report
    db.execute('''INSERT INTO domain_registrations(project_id,domain,checked,source,expiration,status)
        VALUES(?,?,?,?,?,?) ON CONFLICT(project_id,domain) DO UPDATE SET checked=excluded.checked,
            source=excluded.source,expiration=excluded.expiration,status=excluded.status
        WHERE excluded.checked>=domain_registrations.checked''',
               (project, *(report[key] for key in ('domain', 'checked', 'source', 'expiration', 'status'))))
    return report


def records(db, project):
    return [dict(row, days=json.loads(row['days'])) for row in db.execute('''SELECT domain,checked,source,
        expiration,status,days FROM domain_registrations WHERE project_id=? ORDER BY checked DESC,domain''', (project,))]


def configure(db, project, value, days):
    domain = normalize_domain(value)
    if (not isinstance(days, list) or len(days) > len(REMINDER_DAYS)
            or any(type(day) is not int or day not in REMINDER_DAYS for day in days)):
        raise ValueError('Выберите сроки напоминаний из списка.')
    selected = [day for day in REMINDER_DAYS if day in days]
    updated = db.execute('UPDATE domain_registrations SET days=? WHERE project_id=? AND domain=? AND expiration IS NOT NULL',
                         (json.dumps(selected), project, domain))
    if not updated.rowcount:
        raise ValueError('Сначала получите достоверную дату окончания регистрации.')
    return selected


def reminders(db, now=None, *, include_project_id=False):
    clock = datetime.now(UTC) if now is None else now
    result = []
    for row in db.execute('''SELECT projects.id AS project_id,projects.name AS project,domain,expiration,days,checked
        FROM domain_registrations JOIN projects ON projects.id=domain_registrations.project_id
        WHERE expiration IS NOT NULL ORDER BY expiration,domain,project'''):
        days = json.loads(row['days'])
        delta = (datetime.fromisoformat(row['expiration']) - clock).total_seconds()
        days_left = ceil(delta / 86400)
        reached = [day for day in days if days_left <= day]
        if reached:
            result.append(dict(project=row['project'], domain=row['domain'], expiration=row['expiration'],
                               checked=row['checked'], days_left=days_left, expired=delta <= 0, threshold=min(reached)))
            if include_project_id:
                result[-1]['project_id'] = row['project_id']
    return result
