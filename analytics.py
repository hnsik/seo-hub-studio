"""Read-only search reports and shared analytics API transport."""
from collections import defaultdict
import csv
from datetime import UTC, date, datetime
from http.client import HTTPException, HTTPSConnection
from io import StringIO
import json
from math import isfinite
import re
from urllib.parse import quote, urlencode

from provider_errors import inspect_quota
from render import external

PROVIDERS = {'google': 'www.googleapis.com', 'yandex': 'api.webmaster.yandex.net'}
API_HOSTS = {**PROVIDERS, 'ga4': 'analyticsdata.googleapis.com', 'metrica': 'api-metrika.yandex.net'}
DIMENSIONS = {'query', 'page', 'date', 'country', 'device', 'query_page'}
COLUMNS = ('key', 'clicks', 'impressions', 'ctr', 'position')
LIMIT = 250
DAILY_LIMIT = 366
YANDEX_DEVICES = {'ALL', 'DESKTOP', 'MOBILE', 'TABLET', 'MOBILE_AND_TABLET'}
YANDEX_METRICS = {'TOTAL_CLICKS': 'clicks', 'TOTAL_SHOWS': 'impressions', 'AVG_SHOW_POSITION': 'position'}


class ProviderError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS analytics_reports(
        project_id TEXT NOT NULL, provider TEXT NOT NULL, body TEXT NOT NULL,
        PRIMARY KEY(project_id,provider)
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS analytics_connections(
        project_id TEXT NOT NULL, provider TEXT NOT NULL, target TEXT NOT NULL,
        attempted TEXT NOT NULL, status TEXT NOT NULL,
        PRIMARY KEY(project_id,provider)
    )''')

    db.execute('CREATE TABLE IF NOT EXISTS analytics_query_pages(project_id TEXT PRIMARY KEY, body TEXT NOT NULL)')
    db.execute("""INSERT OR IGNORE INTO analytics_query_pages SELECT project_id,body FROM analytics_reports
                  WHERE provider='google' AND json_extract(body,'$.dimension')='query_page'""")
    db.execute('SAVEPOINT daily_migration')
    columns = {row[1] for row in db.execute('PRAGMA table_info(analytics_daily)')}
    legacy_daily = bool(columns and 'provider' not in columns)
    if legacy_daily:
        db.execute('ALTER TABLE analytics_daily RENAME TO analytics_daily_legacy')
    db.execute('''CREATE TABLE IF NOT EXISTS analytics_daily(
        project_id TEXT NOT NULL, provider TEXT NOT NULL, target TEXT NOT NULL,
        device TEXT NOT NULL, day TEXT NOT NULL, captured TEXT NOT NULL,
        clicks REAL, impressions REAL, position REAL,
        PRIMARY KEY(project_id,provider,target,device,day)
    )''')
    if legacy_daily:
        db.execute("""INSERT INTO analytics_daily
            SELECT project_id,'google',target,'',day,captured,clicks,impressions,position
            FROM analytics_daily_legacy""")
        db.execute('DROP TABLE analytics_daily_legacy')
    if not columns:
        for row in db.execute("SELECT project_id,body FROM analytics_reports WHERE provider='google'"):
            save_daily(db, row['project_id'], json.loads(row['body']))
    db.execute('RELEASE daily_migration')


def save_daily(db, ident, report):
    provider = report['provider']
    target = report.get('target')
    if provider not in PROVIDERS or report.get('dimension') != 'date' or not target:
        return
    device = report.get('device', 'ALL') if provider == 'yandex' else ''
    captured = report.get('fetched', '')
    observations = {}
    conflicts = set()
    for row in report['rows']:
        try:
            day = parse_date(row['key']).isoformat()
        except (KeyError, ValueError):
            continue
        if (report.get('start') and day < report['start']) or (report.get('end') and day > report['end']):
            continue
        values = tuple(number(row.get(key)) for key in ('clicks', 'impressions', 'position'))
        if day in observations and observations[day] != values:
            conflicts.add(day)
        observations[day] = values
    db.executemany('''INSERT INTO analytics_daily VALUES (?,?,?,?,?,?,?,?,?)
                      ON CONFLICT(project_id,provider,target,device,day) DO UPDATE SET
                       captured=excluded.captured,clicks=excluded.clicks,
                       impressions=excluded.impressions,position=excluded.position
                      WHERE excluded.captured>=analytics_daily.captured''',
                   [(ident, provider, target, device, day, captured, *values)
                    for day, values in observations.items() if day not in conflicts])


def latest_daily(db, ident):
    source = db.execute('''SELECT target FROM analytics_daily WHERE project_id=? AND provider='google'
        ORDER BY captured DESC,day DESC,target LIMIT 1''', (ident,)).fetchone()
    if not source:
        return None
    rows = [dict(row) for row in db.execute('''SELECT day AS key,clicks,impressions,position FROM analytics_daily
        WHERE project_id=? AND provider='google' AND target=? ORDER BY day DESC LIMIT ?''',
        (ident, source['target'], DAILY_LIMIT))]
    return dict(provider='google', target=source['target'], dimension='date', end=rows[0]['key'],
                start=rows[-1]['key'], rows=rows)


def saved_reports(db, ident):
    return [json.loads(row['body']) for row in db.execute(
        'SELECT body FROM analytics_reports WHERE project_id=? ORDER BY provider', (ident,))]

def save_report(db, ident, report):
    db.execute('''INSERT INTO analytics_reports VALUES (?,?,?)
                  ON CONFLICT(project_id,provider) DO UPDATE SET body=excluded.body''',
               (ident, report['provider'], json.dumps(report, ensure_ascii=False)))
    if report['provider'] == 'google' and report.get('dimension') == 'query_page':
        save_query_pages(db, ident, report)
    save_daily(db, ident, report)
    return report


def save_query_pages(db, ident, report):
    db.execute('INSERT INTO analytics_query_pages VALUES (?,?) ON CONFLICT(project_id) DO UPDATE SET body=excluded.body',
               (ident, json.dumps(report, ensure_ascii=False)))


def record_connection(db, ident, provider, target, attempted, status):
    db.execute('''INSERT INTO analytics_connections VALUES (?,?,?,?,?)
                  ON CONFLICT(project_id,provider) DO UPDATE SET target=excluded.target,
                      attempted=excluded.attempted,status=excluded.status
                  WHERE excluded.attempted>=analytics_connections.attempted''',
               (ident, provider, target, attempted, status))


def request(provider, path, token, data=None, *, inspection=False):
    host = 'searchconsole.googleapis.com' if inspection and provider == 'google' else API_HOSTS[provider]
    connection = HTTPSConnection(host, timeout=20)
    try:
        body = json.dumps(data).encode() if data is not None else None
        authorization = ('Bearer ' if provider in {'google', 'ga4'} else 'OAuth ') + token
        connection.request('POST' if data is not None else 'GET', path, body,
                           {'Authorization': authorization, 'Content-Type': 'application/json',
                            'Accept': 'application/json', 'User-Agent': 'SEOHubStudio'})
        response = connection.getresponse()
        inspect_quota(response, provider)
        if response.status in (401, 403):
            raise ProviderError('authorization', 'Провайдер отклонил авторизацию. Проверьте токен и права на ресурс.')
        if response.status == 404:
            raise ProviderError('not_found', 'Провайдер не нашёл указанный ресурс. Проверьте точный идентификатор.')
        if response.status == 429:
            raise ProviderError('rate_limit', 'Провайдер ограничил частоту запросов. Повторите позже.')
        if response.status != 200:
            raise ProviderError('http_error', f'Провайдер вернул HTTP {response.status}.')
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ProviderError('invalid_response', 'Слишком большой ответ провайдера.')
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError) as exc:
            raise ProviderError('invalid_response', 'Провайдер вернул ответ неожиданного формата.') from exc
        if not isinstance(value, dict):
            raise ProviderError('invalid_response', 'Провайдер вернул ответ неожиданного формата.')
        return value
    except (OSError, HTTPException) as exc:
        raise ProviderError('unavailable', 'Не удалось связаться с провайдером аналитики.') from exc
    finally:
        connection.close()

def field(data, key, length=300):
    content = data.get(key, '')
    if not isinstance(content, str) or len(content) > length:
        raise ValueError('Некорректное поле: ' + key)
    return content.strip()

def parse_date(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError('Укажите даты в формате YYYY-MM-DD.')
    return date.fromisoformat(value)


def report_dates(data):
    start, end = parse_date(field(data, 'start')), parse_date(field(data, 'end'))
    if not 0 <= (end - start).days < DAILY_LIMIT:
        raise ValueError('Допустимый диапазон отчёта — до 366 дней.')
    return start, end


def access_token(data):
    token = field(data, 'token', 4096)
    if not re.fullmatch(r'[A-Za-z0-9_~+./=-]{8,4096}', token):
        raise ValueError('Укажите OAuth Access Token провайдера.')
    return token


def number(value):
    return value if type(value) in (int, float) and isfinite(value) and value >= 0 else None

def google_query(property_id, token, parameters):
    if not external(property_id) and not re.fullmatch(r'sc-domain:[\w.-]+', property_id):
        raise ValueError('Укажите точный URL ресурса Search Console или sc-domain:example.com.')
    return request('google', '/webmasters/v3/sites/' + quote(property_id, safe='') + '/searchAnalytics/query',
                   token, parameters)


def google(property_id, token, start, end, dimension):
    if dimension not in DIMENSIONS:
        raise ValueError('Выберите параметр разбивки отчёта.')
    dimensions = ['query', 'page'] if dimension == 'query_page' else [dimension]
    limit = DAILY_LIMIT if dimension == 'date' else LIMIT
    response = google_query(property_id, token, {'startDate': str(start), 'endDate': str(end),
                                                 'dimensions': dimensions, 'rowLimit': limit,
                                                 'type': 'web', 'dataState': 'final'})
    observations = response.get('rows', [])
    if not isinstance(observations, list):
        raise ProviderError('invalid_response', 'Google вернул отчёт неожиданного формата.')
    rows = []
    for row in observations[:limit]:
        if not isinstance(row, dict):
            continue
        keys = row.get('keys')
        if not isinstance(keys, list) or len(keys) != len(dimensions) or not all(isinstance(key, str) for key in keys):
            continue
        ctr = number(row.get('ctr'))
        rows.append(dict(key=keys[0], clicks=number(row.get('clicks')), impressions=number(row.get('impressions')),
                         ctr=ctr * 100 if ctr is not None and ctr <= 1 else None, position=number(row.get('position'))))
        if dimension == 'query_page':
            rows[-1]['page'] = keys[1]
    return rows, str(start), str(end)

def yandex_host_path(host_id, token):
    if not re.fullmatch(r'https?:[^\s/:?#]+:\d{1,5}', host_id):
        raise ValueError('Введите Host ID Яндекс Вебмастера, например https:example.com:443.')
    user_id = request('yandex', '/v4/user', token).get('user_id')
    if type(user_id) is not int or user_id <= 0:
        raise ProviderError('invalid_response', 'Яндекс не вернул идентификатор пользователя.')
    return f'/v4/user/{user_id}/hosts/{quote(host_id, safe="")}'


def yandex(host_id, token, start, end, device, dimension='query'):
    if device not in YANDEX_DEVICES:
        raise ValueError('Выберите тип устройства.')
    path = yandex_host_path(host_id, token) + '/search-queries/'
    options = [('device_type_indicator', device)]
    options.extend(('query_indicator', value) for value in YANDEX_METRICS)
    if dimension == 'date':
        options.extend([('date_from', f'{start}T00:00:00+03:00'), ('date_to', f'{end}T23:59:59+03:00')])
        response = request('yandex', path + 'all/history?' + urlencode(options), token)
        return yandex_history(response, start, end), str(start), str(end)
    options.extend([('order_by', 'TOTAL_CLICKS'), ('limit', LIMIT), ('date_from', str(start)), ('date_to', str(end))])
    response = request('yandex', path + 'popular?' + urlencode(options), token)
    observations = response.get('queries', [])
    if not isinstance(observations, list):
        raise ProviderError('invalid_response', 'Яндекс вернул отчёт неожиданного формата.')
    rows = []
    for row in observations[:LIMIT]:
        if not isinstance(row, dict):
            continue
        key = row.get('query_text')
        if not isinstance(key, str):
            continue
        indicators = row.get('indicators', {})
        if not isinstance(indicators, dict):
            continue
        clicks, impressions = number(indicators.get('TOTAL_CLICKS')), number(indicators.get('TOTAL_SHOWS'))
        ctr = 100 * clicks / impressions if clicks is not None and impressions else None
        rows.append(dict(key=key, clicks=clicks, impressions=impressions, ctr=ctr,
                         position=number(indicators.get('AVG_SHOW_POSITION'))))
    return rows, response.get('date_from') or str(start), response.get('date_to') or str(end)


def yandex_history(response, start, end):
    indicators = response.get('indicators', {})
    if not isinstance(indicators, dict):
        raise ProviderError('invalid_response', 'Яндекс вернул историю неожиданного формата.')
    days = defaultdict(dict)
    for indicator, key in YANDEX_METRICS.items():
        entries = indicators.get(indicator, [])
        if not isinstance(entries, list):
            raise ProviderError('invalid_response', 'Яндекс вернул историю неожиданного формата.')
        for item in entries:
            if not isinstance(item, dict) or not isinstance(item.get('date'), str):
                continue
            try:
                day = datetime.fromisoformat(item['date']).date()
            except ValueError:
                continue
            if start <= day <= end:
                value = number(item.get('value'))
                metrics = days[day]
                metrics[key] = value if metrics.get(key, value) == value else None
    rows = []
    for day, metrics in sorted(days.items()):
        if all(value is None for value in metrics.values()):
            continue
        clicks, impressions = metrics.get('clicks'), metrics.get('impressions')
        ctr = 100 * clicks / impressions if clicks is not None and impressions else None
        rows.append(dict(key=day.isoformat(), clicks=clicks, impressions=impressions, ctr=ctr,
                         position=metrics.get('position')))
    return rows


def load(data):
    provider = field(data, 'provider')
    target = field(data, 'target')
    if provider not in PROVIDERS:
        raise ValueError('Выберите провайдера.')
    token = access_token(data)
    start, end = report_dates(data)
    dimension = field(data, 'dimension')
    device = ''
    if provider == 'google':
        rows, first, last = google(target, token, start, end, dimension)
    else:
        dimension = dimension or 'query'
        if dimension not in {'query', 'date'}:
            raise ValueError('Выберите отчёт по запросам или по датам.')
        device = field(data, 'device') or 'ALL'
        rows, first, last = yandex(target, token, start, end, device, dimension)
    report = dict(provider=provider, target=target, dimension=dimension, start=first, end=last,
                  fetched=datetime.now(UTC).isoformat(), limit=DAILY_LIMIT if dimension == 'date' else LIMIT, rows=rows)
    if dimension == 'query_page':
        report['overlaps'] = overlapping_queries(rows)
    if device:
        report['device'] = device
    return report

def overlapping_queries(rows):
    matches = defaultdict(dict)
    for row in rows:
        if row['impressions'] and row.get('page'):
            matches[row['key']][row['page']] = row['impressions']
    overlaps = [dict(query=query, pages=len(urls), impressions=sum(urls.values()))
                for query, urls in matches.items() if len(urls) > 1]
    return sorted(overlaps, key=lambda row: (-row['impressions'], row['query']))

def export_csv(report):
    output = StringIO(newline='')
    writer = csv.writer(output)
    with_pages = report['dimension'] == 'query_page'
    headers = ['key', 'page', *COLUMNS[1:]] if with_pages else COLUMNS
    scope = [report['device']] if report['provider'] == 'yandex' and report['dimension'] == 'date' else []
    writer.writerow(['provider', 'property', 'dimension', 'start', 'end', *headers,
                     *(['device'] if scope else [])])
    for row in report['rows']:
        key = row['key']
        if key.lstrip().startswith(('=', '+', '-', '@')):
            key = "'" + key
        columns = [key]
        if with_pages:
            path = row['page']
            columns.append("'" + path if path.lstrip().startswith(('=', '+', '-', '@')) else path)
        writer.writerow([report['provider'], report['target'], report['dimension'], report['start'],
                         report['end'], *columns, *(row[name] for name in COLUMNS[1:]), *scope])
    return output.getvalue().encode('utf-8-sig')
