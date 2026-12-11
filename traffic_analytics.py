"""Daily website traffic from authorized GA4 and Yandex Metrica resources."""
from collections import defaultdict
import csv
from datetime import UTC, datetime
from io import StringIO
import re
from urllib.parse import urlencode

import analytics

PROVIDERS = {'ga4', 'metrica'}
METRICS = ('organic_sessions', 'outbound_clicks')


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS traffic_daily(
        project_id TEXT NOT NULL, provider TEXT NOT NULL, target TEXT NOT NULL,
        day TEXT NOT NULL, metric TEXT NOT NULL, captured TEXT NOT NULL, amount INTEGER NOT NULL,
        PRIMARY KEY(project_id,provider,target,day,metric)
    )''')


def match(field, value):
    return {'filter': {'fieldName': field, 'stringFilter': {'matchType': 'EXACT', 'value': value}}}


def ga4_rows(target, token, start, end):
    path = f'/v1beta/properties/{target}:batchRunReports'
    filters = (
        ('sessions', match('sessionDefaultChannelGroup', 'Organic Search')),
        ('eventCount', {'andGroup': {'expressions': [match('eventName', 'click'), match('outbound', 'true')]}}),
    )
    requests = [dict(dateRanges=[{'startDate': str(start), 'endDate': str(end)}],
                     dimensions=[{'name': 'date'}], metrics=[{'name': metric}], dimensionFilter=condition,
                     limit=str(analytics.DAILY_LIMIT), keepEmptyRows=True)
                for metric, condition in filters]
    data = analytics.request('ga4', path, token, {'requests': requests})
    reports = data.get('reports')
    if not isinstance(reports, list) or len(reports) != len(METRICS):
        raise invalid_response()
    days = defaultdict(dict)
    try:
        for metric, report in zip(METRICS, reports, strict=True):
            meta = report.get('metadata', {})
            rows = report.get('rows', [])
            if not isinstance(rows, list):
                raise invalid_response()
            if (meta.get('dataLossFromOtherRow') or meta.get('subjectToThresholding')
                or meta.get('samplingMetadatas') or report.get('rowCount', len(rows)) > len(rows)):
                raise partial_response()
            for row in rows:
                key, count = row['dimensionValues'][0]['value'], row['metricValues'][0]['value']
                if not re.fullmatch(r'[0-9]{8}', key) or not re.fullmatch(r'[0-9]{1,16}', count):
                    raise invalid_response()
                day = f'{key[:4]}-{key[4:6]}-{key[6:]}'
                add_observation(days, start, end, day, metric, int(count))
    except (AttributeError, IndexError, KeyError, TypeError) as exc:
        raise invalid_response() from exc
    return days


def metrica_rows(target, token, start, end):
    options = {'ids': target, 'date1': str(start), 'date2': str(end), 'dimensions': 'ym:s:date',
               'metrics': 'ym:s:visits', 'filters': "ym:s:lastTrafficSource=='organic'",
               'accuracy': 'full', 'limit': analytics.DAILY_LIMIT}
    result = analytics.request('metrica', '/stat/v1/data?' + urlencode(options), token)
    days = defaultdict(dict)
    try:
        rows = result['data']
        if not isinstance(rows, list):
            raise invalid_response()
        if result.get('sampled') or result.get('total_rows', len(rows)) > len(rows):
            raise partial_response()
        for row in rows:
            count = row['metrics'][0]
            if type(count) not in (int, float) or not 0 <= count <= 2**53 - 1 or int(count) != count:
                raise invalid_response()
            add_observation(days, start, end, row['dimensions'][0]['name'], 'organic_sessions', int(count))
    except (IndexError, KeyError, TypeError) as exc:
        raise invalid_response() from exc
    return days


def add_observation(days, start, end, key, metric, count):
    try:
        day = analytics.parse_date(key)
    except ValueError as exc:
        raise invalid_response() from exc
    if metric in days.get(key, {}) or not start <= day <= end or not 0 <= count <= 2**53 - 1:
        raise invalid_response()
    days[key][metric] = count


def invalid_response():
    return analytics.ProviderError('invalid_response', 'Провайдер вернул дневные данные неожиданного формата.')


def partial_response():
    return analytics.ProviderError('partial_data', 'Провайдер вернул ограниченную выборку. Попробуйте другой период.')


def load(data):
    provider, target = analytics.field(data, 'provider'), analytics.field(data, 'target')
    if provider not in PROVIDERS or not re.fullmatch(r'[1-9][0-9]{0,18}', target):
        raise ValueError('Укажите числовой ID ресурса GA4 или счётчика Метрики.')
    start, end = analytics.report_dates(data)
    token = analytics.access_token(data)
    fetch = ga4_rows if provider == 'ga4' else metrica_rows
    days = fetch(target, token, start, end)
    rows = [dict(key=day, **{metric: values.get(metric) for metric in METRICS})
            for day, values in sorted(days.items())]
    return dict(provider=provider, target=target, dimension='date', start=str(start), end=str(end),
                fetched=datetime.now(UTC).isoformat(), limit=analytics.DAILY_LIMIT, rows=rows)


def save_report(db, ident, report):
    analytics.save_report(db, ident, report)
    db.executemany('''INSERT INTO traffic_daily VALUES (?,?,?,?,?,?,?)
                      ON CONFLICT(project_id,provider,target,day,metric) DO UPDATE SET
                          captured=excluded.captured, amount=excluded.amount
                      WHERE excluded.captured>=traffic_daily.captured''',
                   [(ident, report['provider'], report['target'], row['key'], metric, report['fetched'], row[metric])
                    for row in report['rows'] for metric in METRICS if row[metric] is not None])
    return report


def export_csv(report):
    metrics = METRICS if report['provider'] == 'ga4' else METRICS[:1]
    output = StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(['provider', 'property', 'date', *metrics])
    for row in report['rows']:
        writer.writerow([report['provider'], report['target'], row['key'], *(row[key] for key in metrics)])
    return output.getvalue().encode('utf-8-sig')
