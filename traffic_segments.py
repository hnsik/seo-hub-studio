"""Aggregate traffic reports. Never persist click URLs or individual events."""
import csv
from datetime import UTC, datetime
from io import StringIO
import json
import re
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

import analytics
from link_manager import UTM, locations
from render import external
from research import spreadsheet_cell
from storage import Conflict
from traffic_analytics import invalid_response, match, partial_response

LIMIT = 250
MAX_COUNT = 2**53 - 1
GROUPS = {
    'source': ('sessionSource', 'sessionMedium'),
    'country': ('country',),
    'device': ('deviceCategory',),
    'campaign': ('sessionSource', 'sessionMedium', 'sessionCampaignName'),
    'outbound': ('linkUrl',),
}
METRICS = ('sessions', 'organic_sessions', 'views', 'outbound_clicks')


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS traffic_segments(
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL, fetched TEXT NOT NULL, body TEXT NOT NULL
    )''')
    db.execute('''CREATE INDEX IF NOT EXISTS traffic_segments_history
                  ON traffic_segments(project_id, fetched DESC)''')


def columns(group):
    if not isinstance(group, str) or group not in GROUPS:
        raise ValueError('Выберите группировку трафика.')
    if group == 'outbound':
        return UTM, ('outbound_clicks',)
    return GROUPS[group], METRICS


def label(value):
    if (not isinstance(value, str) or len(value) > 200 or not value.isprintable()
            or any(s in value for s in ('@', '://', '?', '#', '&', '\\'))
            or re.fullmatch(r'[+0-9 ()-]*[0-9][0-9 ()-]{8,}', value)):
        raise ValueError('Оставьте только короткие названия групп без контактов, URL и идентификаторов.')
    return value.strip()


def tags(address):
    if address == '(not set)':
        return ('',) * len(UTM)
    if not isinstance(address, str) or len(address) > 8192 or not external(address):
        raise ValueError('В отчёте есть некорректный адрес перехода.')
    values = {}
    for key, value in parse_qsl(urlsplit(address).query, keep_blank_values=True, errors='strict',
                                max_num_fields=256):
        key = key.lower()
        if key in UTM:
            if key in values:
                raise ValueError('Для одного адреса указаны повторяющиеся метки UTM.')
            values[key] = label(value)
    return tuple(values.get(k, '') for k in UTM)


def count(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,16}', value) or int(value) > MAX_COUNT:
        raise ValueError('Ожидается целое неотрицательное число.')
    return int(value)


def csv_rows(group, content):
    dimensions, metrics = columns(group)
    if not isinstance(content, str) or not content or len(content.encode('utf-8', 'replace')) > 512 * 1024:
        raise ValueError('Выберите CSV в UTF-8 до 512 КиБ.')
    result = {}
    try:
        reader = csv.reader(StringIO(content.removeprefix('\ufeff'), newline=''), strict=True)
        header = [*dimensions, *metrics]
        if next(reader, None) != header:
            raise ValueError('Нужны столбцы из образца для выбранной группировки.')
        for i, row in enumerate(reader, 2):
            if not row:
                continue
            if len(row) != len(header) or len(result) >= LIMIT:
                raise ValueError(f'Проверьте число столбцов в строке {i} и предел в {LIMIT} групп.')
            key = tuple(label(v) for v in row[:len(dimensions)])
            if (not any(key) and group != 'outbound') or key in result:
                raise ValueError(f'В строке {i} пустая или повторяющаяся группа.')
            values = {m: count(v) if v else None for m, v in zip(metrics, row[len(key):], strict=True)}
            if all(v is None for v in values.values()):
                raise ValueError(f'В строке {i} нет показателей.')
            result[key] = values
    except csv.Error as exc:
        raise ValueError('Проверьте кавычки и длину полей CSV.') from exc
    if not result:
        raise ValueError('В файле нет данных.')
    return result


def request_ga4(group, target, token, start, end):
    outbound = {'andGroup': {'expressions': [match('eventName', 'click'), match('outbound', 'true')]}}
    requests = [({'outbound_clicks': 'eventCount'}, outbound)]
    if group != 'outbound':
        requests = [({'sessions': 'sessions', 'views': 'screenPageViews'}, None),
                    ({'organic_sessions': 'sessions'}, match('sessionDefaultChannelGroup', 'Organic Search')),
                    *requests]
    batch = []
    for fields, condition in requests:
        item = dict(dateRanges=[{'startDate': str(start), 'endDate': str(end)}],
                    dimensions=[{'name': k} for k in GROUPS[group]],
                    metrics=[{'name': k} for k in fields.values()], limit=str(LIMIT), keepEmptyRows=True)
        if condition:
            item['dimensionFilter'] = condition
        batch.append(item)
    result = analytics.request('ga4', f'/v1beta/properties/{target}:batchRunReports', token,
                               {'requests': batch})
    return parse_ga4(group, requests, result)


def parse_ga4(group, requests, response):
    result = {}
    try:
        reports = response['reports']
        if not isinstance(reports, list) or len(reports) != len(requests):
            raise invalid_response()
        for (fields, _), report in zip(requests, reports):
            rows = report.get('rows', [])
            meta = report.get('metadata', {})
            if not isinstance(rows, list) or not isinstance(meta, dict):
                raise invalid_response()
            if (len(rows) > LIMIT or report.get('rowCount', len(rows)) != len(rows)
                    or any(meta.get(k) for k in ('dataLossFromOtherRow', 'samplingMetadatas',
                                                  'subjectToThresholding'))
                    or meta.get('schemaRestrictionResponse', {}).get('activeMetricRestrictions')):
                raise partial_response()
            for header, expected in (('dimensionHeaders', GROUPS[group]), ('metricHeaders', tuple(fields.values()))):
                if header in report and tuple(h['name'] for h in report[header]) != expected:
                    raise invalid_response()
            seen = set()
            for row in rows:
                raw = tuple(v['value'] for v in row['dimensionValues'])
                if len(raw) != len(GROUPS[group]) or raw in seen:
                    raise invalid_response()
                seen.add(raw)
                key = tags(raw[0]) if group == 'outbound' else tuple(label(v) for v in raw)
                if group != 'outbound' and (not any(key) or any(v != clean for v, clean in zip(raw, key))):
                    raise invalid_response()
                values = result.setdefault(key, {})
                for field, metric in zip(fields, row['metricValues'], strict=True):
                    value = count(metric['value'])
                    values[field] = values.get(field, 0) + value
            if len(result) > LIMIT:
                raise partial_response()
    except analytics.ProviderError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise invalid_response() from exc
    return result


def load(options):
    group, provider = options.get('group'), options.get('provider')
    dimensions, metrics = columns(group)
    start, end = analytics.report_dates(options)
    target = ''
    if provider == 'csv':
        groups = csv_rows(group, options.get('content'))
    elif provider == 'ga4':
        target = analytics.field(options, 'target')
        if not re.fullmatch(r'[1-9][0-9]{0,18}', target):
            raise ValueError('Укажите числовой ID ресурса GA4.')
        groups = request_ga4(group, target, analytics.access_token(options), start, end)
    else:
        raise ValueError('Выберите CSV или GA4.')
    rows = []
    for key, values in groups.items():
        if (values.get('sessions') is not None and values.get('organic_sessions') is not None
                and values['organic_sessions'] > values['sessions']):
            raise ValueError('Число органических сеансов превышает общее число сеансов.')
        rows.append(dict(zip(dimensions, key, strict=True), **{k: values.get(k) for k in metrics}))
    totals = {name: sum(row[name] for row in rows)
              if rows and all(row[name] is not None for row in rows) else None for name in metrics}
    if any(v is not None and v > MAX_COUNT for v in totals.values()):
        raise ValueError('Итоговое число слишком велико.')
    primary = metrics[0]
    rows.sort(key=lambda row: (-(row[primary] if row[primary] is not None else -1),
                               tuple(row[k] for k in dimensions)))
    return dict(id=uuid4().hex, provider=provider, group=group, target=target, start=str(start), end=str(end),
                fetched=datetime.now(UTC).isoformat(), rows=rows, totals=totals)


def compare(report, project):
    if report['group'] != 'outbound':
        return report
    places = {}
    skipped = 0
    for page, _, _, _, address in locations(project):
        if not external(address):
            continue
        try:
            key = tags(address)
        except ValueError:
            skipped += 1
            continue
        if any(key):
            places.setdefault(key, []).append((page.get('slug') or 'index') + '.html')
    rows = []
    for row in report['rows']:
        key = tuple(row[k] for k in UTM)
        pages = places.pop(key, [])
        rows.append(dict(row, links=len(pages) if any(key) else None, pages=sorted(set(pages))))
    return dict(report, rows=rows, revision=project['revision'], skipped=skipped,
                unmatched=sum(map(len, places.values())))


def save(store, project, report):
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current = store.get_in_transaction(db, project['id'])
        if current['revision'] != project['revision']:
            raise Conflict('Проект изменился во время загрузки. Повторите запрос.')
        db.execute('INSERT INTO traffic_segments VALUES (?,?,?,?)',
                   (report['id'], project['id'], report['fetched'], json.dumps(report, ensure_ascii=False)))
        db.execute('''DELETE FROM traffic_segments WHERE project_id=? AND id NOT IN
                      (SELECT id FROM traffic_segments WHERE project_id=? ORDER BY fetched DESC,rowid DESC LIMIT 30)''',
                   (project['id'], project['id']))
    return compare(report, project)


def history(db, ident):
    return [dict(row) for row in db.execute('''SELECT id,fetched,json_extract(body,'$.provider') AS provider,
        json_extract(body,'$.group') AS "group",json_extract(body,'$.start') AS start,
        json_extract(body,'$.end') AS end, json_extract(body,'$.target') AS target
        FROM traffic_segments WHERE project_id=? ORDER BY fetched DESC,rowid DESC LIMIT 30''', (ident,))]


def saved(db, project, key):
    if not isinstance(key, str):
        raise ValueError('Выберите сохранённый отчёт.')
    row = db.execute('SELECT body FROM traffic_segments WHERE project_id=? AND id=?',
                     (project['id'], key)).fetchone()
    if not row:
        raise KeyError('Отчёт не найден в этом проекте.')
    return compare(json.loads(row['body']), project)


def remove(db, ident, key, confirmed):
    if confirmed is not True or not isinstance(key, str):
        raise ValueError('Подтвердите удаление отчёта.')
    if not db.execute('DELETE FROM traffic_segments WHERE id=? AND project_id=?', (key, ident)).rowcount:
        raise KeyError('Отчёт не найден в этом проекте.')


def csv_data(group, report=None):
    dimensions, metrics = columns(group)
    fields = [*dimensions, *metrics]
    stream = StringIO(newline='')
    writer = csv.writer(stream)
    if report is None:
        writer.writerow(fields)
        example = dict(country='Canada', deviceCategory='mobile', sessionSource='newsletter',
                       sessionMedium='email', sessionCampaignName='summer', utm_source='guide',
                       utm_medium='referral', utm_campaign='summer', sessions=120, organic_sessions=0,
                       views=236, outbound_clicks=14)
        writer.writerow([example.get(k, '') for k in fields])
    else:
        extra = ['links', 'pages', 'revision'] if group == 'outbound' else []
        writer.writerow(['provider', 'target', 'start', 'end', *fields, *extra])
        for row in report['rows']:
            details = [row['links'], ' '.join(row['pages']), report['revision']] if extra else []
            writer.writerow([report['provider'], report['target'], report['start'], report['end'],
                             *(spreadsheet_cell(row[k]) for k in fields), *details])
    return stream.getvalue().encode('utf-8-sig')
