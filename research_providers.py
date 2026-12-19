"""Load GEO research from explicitly selected, read-only webmaster reports."""
import re
from urllib.parse import urlsplit

import analytics
from geo_countries import ALPHA2, ALPHA3
from render import LANG
import research

PROVIDERS = {'google': 'Google Search Console', 'yandex': 'Яндекс Вебмастер'}
DEVICES = {'all', 'desktop', 'mobile', 'tablet'}
YANDEX_REGIONS = {
    225: 'Россия',
    1: 'Москва и Московская область',
    10174: 'Санкт-Петербург и Ленинградская область',
    10995: 'Краснодарский край',
    11316: 'Новосибирская область',
    11119: 'Республика Татарстан',
    11162: 'Свердловская область',
}
YANDEX_QUERY_LIMIT = 200
YANDEX_METRICS = {
    'DEMAND': 'volume', 'IMPRESSIONS': 'site_impressions', 'CLICKS': 'site_clicks',
    'CTR': 'site_ctr', 'POSITION': 'site_position',
}
GOOGLE_METRICS = {'impressions': 'site_impressions', 'clicks': 'site_clicks',
                  'ctr': 'site_ctr', 'position': 'site_position'}


def source_options():
    return {'yandex_regions': [{'id': key, 'name': value} for key, value in YANDEX_REGIONS.items()]}


def metric(field, value):
    upper = {'site_ctr': 100, 'site_position': 1_000_000}.get(field, 999_999_999_999)
    if type(value) not in (int, float) or not 0 <= value <= upper:
        return None
    if field in ('volume', *research.SITE_COUNTS):
        return int(value) if value == int(value) else None
    return value


def make_row(settings, query, country, device, start, end, measurements, region=''):
    base = dict(country=country, language=settings['language'], engine=settings['provider'], query=query, device=device,
                source=f"{PROVIDERS[settings['provider']]} · {settings['target']}", date=end, period_start=start, region=region)
    return research.validate_row({**base, **{key: str(value) for key, value in measurements.items() if value is not None}})


def group_options(data):
    provider = analytics.field(data, 'provider')
    if provider not in PROVIDERS:
        raise ValueError('Выберите источник отчёта GEO.')
    target = analytics.field(data, 'target')
    language = analytics.field(data, 'language', 30)
    if not LANG.fullmatch(language):
        raise ValueError('Укажите язык исследования, например ru или pt-BR.')
    device = analytics.field(data, 'device').lower() or 'all'
    if device not in DEVICES:
        raise ValueError('Выберите устройство для отчёта.')
    start, end = (str(day) for day in analytics.report_dates(data))
    settings = dict(provider=provider, target=target, language=language, device=device,
                    start=start, end=end, query=analytics.field(data, 'query', 500))
    if provider == 'google':
        parts = urlsplit(target)
        if parts.query or parts.fragment:
            raise ValueError('Укажите ресурс Search Console без параметров и якоря.')
        country = research.comparison_filters({'country': analytics.field(data, 'country', 1000)}).get('country', '')
        if country and any(code not in ALPHA3 for code in country.split(',')):
            raise ValueError('Укажите поддерживаемые двухбуквенные коды стран.')
        settings['country'] = country
    else:
        region_id = data.get('region_id')
        if type(region_id) is not int or region_id not in YANDEX_REGIONS:
            raise ValueError('Выберите регион Яндекс Вебмастера.')
        settings['region_id'] = region_id
        settings['region'] = YANDEX_REGIONS[region_id]
    return settings


def google_rows(settings, token):
    countries = settings['country'].split(',') if settings['country'] else []
    filters = []
    if settings['query']:
        filters.append({'dimension': 'query', 'operator': 'contains', 'expression': settings['query']})
    if settings['device'] != 'all':
        filters.append({'dimension': 'device', 'operator': 'equals', 'expression': settings['device'].upper()})
    group = {'groupType': 'and'}
    if filters:
        group['filters'] = filters
    if countries:
        group['filterLists'] = [{'dimension': 'country', 'expressions': [ALPHA3[code] for code in countries]}]
    params = dict(startDate=settings['start'], endDate=settings['end'], dataState='final', type='web',
                  dimensions=['query', 'country', 'device'], rowLimit=research.MAX_ROWS)
    if filters or countries:
        params['dimensionFilterGroups'] = [group]
    response = analytics.google_query(settings['target'], token, params)
    items = response.get('rows', [])
    if not isinstance(items, list):
        raise analytics.ProviderError('invalid_response', 'Google вернул отчёт неожиданного формата.')
    rows = []
    for item in items[:research.MAX_ROWS]:
        keys = item.get('keys') if isinstance(item, dict) else None
        if not isinstance(keys, list) or len(keys) != 3 or not all(isinstance(key, str) for key in keys):
            continue
        query, code, device = keys[0].strip(), ALPHA2.get(keys[1].upper()), keys[2].lower()
        if (not 1 <= len(query) <= 500 or not code or device not in DEVICES - {'all'}
                or (countries and code not in countries) or settings['device'] not in ('all', device)):
            continue
        values = {field: metric(field, item.get(key)) for key, field in GOOGLE_METRICS.items()}
        ctr = item.get('ctr')
        values['site_ctr'] = ctr * 100 if type(ctr) in (int, float) and 0 <= ctr <= 1 else None
        if any(value is not None for value in values.values()):
            rows.append(make_row(settings, query, code, device, settings['start'], settings['end'], values))
    return rows, len(items) >= research.MAX_ROWS


def yandex_daily(statistics, start, end):
    if not isinstance(statistics, list):
        return {}
    days = {}
    for entry in statistics:
        if not isinstance(entry, dict) or not isinstance(entry.get('field'), str):
            continue
        field = YANDEX_METRICS.get(entry['field'])
        if not field:
            continue
        try:
            day = str(analytics.parse_date(entry.get('date')))
        except ValueError:
            continue
        if not start <= day <= end:
            continue
        value = metric(field, entry.get('value'))
        if value is None:
            continue
        measures = days.setdefault(day, {})
        if field in measures and measures[field] != value:
            raise analytics.ProviderError('invalid_response', 'Яндекс вернул противоречивые показатели на одну дату.')
        measures[field] = value
    return days


def yandex_rows(settings, token):
    body = dict(limit=YANDEX_QUERY_LIMIT, device_type_indicator=settings['device'].upper(),
                search_location='WEB_LOCATION', text_indicator='QUERY', region_ids=[settings['region_id']])
    if settings['query']:
        body['filters'] = {'text_filters': [{'text_indicator': 'QUERY', 'operation': 'TEXT_CONTAINS',
                                             'value': settings['query']}]}
    path = analytics.yandex_host_path(settings['target'], token) + '/query-analytics/list'
    response = analytics.request('yandex', path, token, body)
    items = response.get('text_indicator_to_statistics')
    count = response.get('count')
    if not isinstance(items, list) or type(count) is not int or count < len(items):
        raise analytics.ProviderError('invalid_response', 'Яндекс вернул отчёт неожиданного формата.')
    rows = []
    region = settings['region'] if settings['region_id'] != 225 else ''
    for item in items[:YANDEX_QUERY_LIMIT]:
        indicator = item.get('text_indicator') if isinstance(item, dict) else None
        if not isinstance(indicator, dict) or indicator.get('type') != 'QUERY' or not isinstance(indicator.get('value'), str):
            continue
        query = indicator['value'].strip()
        if not 1 <= len(query) <= 500:
            continue
        days = yandex_daily(item.get('statistics'), settings['start'], settings['end'])
        for day, metrics in sorted(days.items(), reverse=True):
            rows.append(make_row(settings, query, 'RU', settings['device'], day, day, metrics, region))
    return rows, count > len(items) or len(items) > YANDEX_QUERY_LIMIT or len(rows) > research.MAX_ROWS


def unique_rows(rows):
    unique = {}
    for row in rows:
        key = tuple(row[field] for field in ('query', 'country', 'region', 'device', 'date'))
        if key in unique and unique[key] != row:
            raise analytics.ProviderError('invalid_response', 'Источник вернул разные значения для одного наблюдения.')
        unique[key] = row
    return list(unique.values())


def load(data):
    name = research.dataset_name(data.get('name'))
    settings = group_options(data)
    token = analytics.access_token(data)
    load_rows = google_rows if settings['provider'] == 'google' else yandex_rows
    rows, limited = load_rows(settings, token)
    rows = unique_rows(rows)
    if not rows:
        raise ValueError('По выбранным параметрам источник не вернул наблюдений.')
    settings.update(limited=limited, rows=min(len(rows), research.MAX_ROWS))
    return name, rows[:research.MAX_ROWS], settings
