"""Local GEO datasets with source provenance and transparent scoring."""
import csv
from datetime import UTC, date, datetime
from io import BytesIO, StringIO
import json
from math import isfinite, log10
import re
from uuid import uuid4

from presets import block, project
from render import LANG

REQUIRED = ('country', 'language', 'engine', 'query', 'source', 'date')
FACTORS = ('demand', 'trend', 'competition', 'content', 'gap', 'difficulty')
SERP_FACTORS = ('serp_quality', 'serp_intent', 'serp_strength', 'serp_links', 'serp_coverage', 'serp_technical')
SITE_COUNTS = ('site_impressions', 'site_clicks')
SITE_METRICS = (*SITE_COUNTS, 'site_ctr', 'site_position')
OPTIONAL = ('region', 'city', 'device', 'volume', 'trend', 'competition', 'content',
            'gap', 'difficulty', 'competitors', 'legal', 'seed_query', 'relation', 'interest', 'interest_scale',
            *SERP_FACTORS, 'period_start', *SITE_METRICS)
FIELDS = REQUIRED + OPTIONAL
REPORT_FIELDS = FIELDS + ('score', 'coverage')
FILTER_FIELDS = ('country', 'language', 'engine', 'query', 'region', 'city', 'device', 'after', 'before')
OBSERVATION_FIELDS = (*REQUIRED, 'region', 'city', 'device', 'period_start', 'seed_query', 'relation', 'interest_scale')
MAX_ROWS = 2000
LIMIT = 2 * 1024 * 1024

def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS research (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, body TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS geo_comparisons (
        id TEXT PRIMARY KEY, dataset TEXT NOT NULL, name TEXT NOT NULL, created TEXT NOT NULL,
        settings TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS geo_comparisons_dataset ON geo_comparisons(dataset)')
    db.execute('''CREATE TABLE IF NOT EXISTS geo_sources (
        dataset TEXT PRIMARY KEY REFERENCES research(id), metadata TEXT NOT NULL
    )''')

def list_datasets(db):
    return [dict(row) for row in db.execute('SELECT id,name FROM research ORDER BY rowid DESC')]

def get_dataset(db, ident):
    row = db.execute('''SELECT research.*, geo_sources.metadata FROM research
                        LEFT JOIN geo_sources ON geo_sources.dataset=research.id WHERE research.id=?''', (ident,)).fetchone()
    if not row:
        raise KeyError('Исследование не найдено.')
    return dict(id=row['id'], name=row['name'], rows=json.loads(row['body']),
                source=json.loads(row['metadata']) if row['metadata'] else None)

def dataset_name(name):
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 140:
        raise ValueError('Укажите название исследования длиной до 140 символов.')
    return name.strip()


def save_dataset(db, name, rows, source=None):
    name = dataset_name(name)
    ident = uuid4().hex
    db.execute('INSERT INTO research VALUES (?,?,?)', (ident, name, json.dumps(rows, ensure_ascii=False)))
    if source is not None:
        db.execute('INSERT INTO geo_sources VALUES (?,?)', (ident, json.dumps(source, ensure_ascii=False)))
    return dict(id=ident, name=name, rows=rows, source=source)


def combine_datasets(db, name, identifiers):
    name = dataset_name(name)
    if not isinstance(identifiers, list) or any(not isinstance(ident, str) for ident in identifiers):
        raise ValueError('Выберите сохранённые исследования.')
    identifiers = list(dict.fromkeys(identifiers))
    if len(identifiers) < 2:
        raise ValueError('Для объединения выберите два или больше исследований.')
    combined = {}
    for ident in identifiers:
        for row in get_dataset(db, ident)['rows']:
            key = tuple(row.get(field) or '' for field in OBSERVATION_FIELDS)
            evidence = {field: row.get(field) for field in FIELDS}
            evidence.update(zip(OBSERVATION_FIELDS, key))
            if key in combined:
                if any(combined[key][field] != evidence[field] for field in FIELDS if field not in OBSERVATION_FIELDS):
                    raise ValueError('В выбранных наборах есть разные показатели для одного наблюдения.')
                continue
            if len(combined) >= MAX_ROWS:
                raise ValueError(f'Один набор поддерживает до {MAX_ROWS} строк.')
            combined[key] = evidence
    return save_dataset(db, name, list(combined.values()))

def read_csv(payload):
    try:
        text = payload.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise ValueError('Сохраните CSV в кодировке UTF-8.') from exc
    stream = StringIO(text, newline='')
    header = next(csv.reader(stream), [])
    delimiter = ','
    if len(header) == 1 and ';' in header[0]:
        delimiter = ';'
    stream.seek(0)
    try:
        reader = csv.DictReader(stream, delimiter=delimiter, strict=True)
        fields = [field.strip().lower() for field in (reader.fieldnames or [])]
        if len(set(fields)) != len(fields) or not set(REQUIRED) <= set(fields):
            raise ValueError('Обязательные колонки CSV: ' + ', '.join(REQUIRED) + '.')
        reader.fieldnames = fields
        rows = []
        for raw in reader:
            if len(rows) >= MAX_ROWS:
                raise ValueError(f'Один набор поддерживает до {MAX_ROWS} строк.')
            try:
                if None in raw or None in raw.values():
                    raise ValueError('число значений отличается от числа колонок')
                rows.append(validate_row(raw))
            except ValueError as exc:
                raise ValueError(f'Строка {reader.line_num}: {exc}') from exc
    except csv.Error as exc:
        raise ValueError('Не удалось прочитать CSV. Проверьте разделители и кавычки.') from exc
    if not rows:
        raise ValueError('CSV не содержит ни одной строки данных.')
    return rows

def validate_row(raw):
    row = {field: raw.get(field, '').strip() for field in FIELDS}
    if any(not row[field] for field in REQUIRED) or any(len(value) > 500 for value in row.values()):
        raise ValueError('заполните обязательные поля и ограничьте каждое поле 500 символами')
    row['country'] = row['country'].upper()
    row['engine'] = row['engine'].lower()
    if not re.fullmatch(r'[A-Z]{2}', row['country']) or not LANG.fullmatch(row['language']):
        raise ValueError('используйте двухбуквенный GEO и языковой код, например BR и pt-BR')
    if row['engine'] not in {'google', 'yandex'}:
        raise ValueError('поисковая система: google или yandex')
    if row['device'] not in {'', 'desktop', 'mobile', 'tablet', 'all'}:
        raise ValueError('устройство: desktop, mobile, tablet или all')
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', row['date']):
        raise ValueError('дата в формате YYYY-MM-DD')
    try:
        end = date.fromisoformat(row['date'])
        if row['period_start']:
            start = date.fromisoformat(row['period_start'])
            if start.isoformat() != row['period_start'] or start > end:
                raise ValueError
    except ValueError as exc:
        raise ValueError('даты наблюдения должны быть в формате YYYY-MM-DD и идти по порядку') from exc
    row['relation'] = row['relation'].lower()
    if row['relation'] not in {'', 'direct', 'suggestion', 'related'}:
        raise ValueError('relation: direct, suggestion или related')
    if row['relation'] in {'suggestion', 'related'} and not row['seed_query']:
        raise ValueError('для подсказок и связанных запросов укажите исходную фразу в seed_query')
    if row['interest'] and not row['interest_scale']:
        raise ValueError('для индекса интереса укажите общую шкалу в interest_scale')
    for field in ('volume', 'competitors', 'trend', 'competition', 'content', 'gap', 'difficulty',
                  'interest', *SERP_FACTORS, *SITE_METRICS):
        value = row[field]
        if not value:
            row[field] = None
            continue
        if field in ('volume', 'competitors', *SITE_COUNTS):
            if not re.fullmatch(r'\d{1,12}', value):
                raise ValueError(f'{field} должно быть целым неотрицательным числом')
            row[field] = int(value)
            continue
        try:
            number = float(value)
        except ValueError as exc:
            raise ValueError(f'{field} должно быть числом') from exc
        lower = -100 if field == 'trend' else 0
        upper = 1_000_000 if field == 'site_position' else 100
        if not isfinite(number) or not lower <= number <= upper:
            raise ValueError(f'{field} должно быть от {lower} до {upper}')
        row[field] = number
    return row

def weights_from(raw):
    if not isinstance(raw, dict) or set(raw) != set(FACTORS):
        raise ValueError('Укажите шесть весов Opportunity Score.')
    if any(type(raw[k]) not in (int, float) or not 0 <= raw[k] <= 100 for k in FACTORS):
        raise ValueError('Вес должен быть числом от 0 до 100.')
    if not sum(raw.values()):
        raise ValueError('Установите ненулевой вес хотя бы одного фактора.')
    return raw


def comparison_filters(raw):
    if (not isinstance(raw, dict) or set(raw) - set(FILTER_FIELDS)
            or any(not isinstance(value, str) or len(value) > (1000 if key == 'country' else 500)
                   for key, value in raw.items())):
        raise ValueError('Некорректные параметры исследования.')
    filters = {key: raw[key].strip() for key in FILTER_FIELDS if key in raw and raw[key].strip()}
    if 'country' in filters:
        codes = dict.fromkeys(item.strip().upper() for item in filters['country'].split(',') if item.strip())
        if not codes or any(not re.fullmatch(r'[A-Z]{2}', code) for code in codes):
            raise ValueError('Используйте двухбуквенные коды стран через запятую.')
        filters['country'] = ','.join(codes)
    for key in ('after', 'before'):
        if key in filters:
            try:
                if date.fromisoformat(filters[key]).isoformat() != filters[key]:
                    raise ValueError
            except ValueError as exc:
                raise ValueError('Укажите дату в формате YYYY-MM-DD.') from exc
    if filters.get('after', '') > filters.get('before', '9999-12-31'):
        raise ValueError('Дата начала должна предшествовать дате окончания или совпадать с ней.')
    return filters


def save_comparison(db, dataset, data):
    name = data.get('name')
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 140:
        raise ValueError('Укажите название сравнения длиной до 140 символов.')
    filters = comparison_filters(data.get('filters', {}))
    weights = weights_from(data.get('weights'))
    if not db.execute('SELECT 1 FROM research WHERE id=?', (dataset,)).fetchone():
        raise KeyError('Исследование не найдено.')
    result = dict(id=uuid4().hex, name=name.strip(), created=datetime.now(UTC).isoformat(),
                  filters=filters, weights=weights)
    db.execute('INSERT INTO geo_comparisons VALUES (?,?,?,?,?)',
               (result['id'], dataset, result['name'], result['created'],
                json.dumps({'filters': filters, 'weights': weights}, ensure_ascii=False)))
    return result


def comparisons(db, dataset):
    return [dict(id=row['id'], name=row['name'], created=row['created'], **json.loads(row['settings']))
            for row in db.execute('SELECT * FROM geo_comparisons WHERE dataset=? ORDER BY rowid DESC', (dataset,))]

def scored(row, weights):
    volume = row['volume']
    scores = {
        'demand': min(100, 20 * log10(1 + volume)) if volume is not None else None,
        'trend': (100 + row['trend']) / 2 if row['trend'] is not None else None,
        'competition': 100 - row['competition'] if row['competition'] is not None else None,
        'content': row['content'], 'gap': row['gap'],
        'difficulty': 100 - row['difficulty'] if row['difficulty'] is not None else None,
    }
    total = sum(weights.values())
    coverage = sum(weight for key, weight in weights.items() if scores[key] is not None)
    value = (round(sum(weights[k] * scores[k] for k in weights if weights[k]) / total, 1)
             if coverage == total else None)
    return dict(row, score=value, coverage=round(100 * coverage / total))

def filtered_rows(rows, filters):
    if not isinstance(filters, dict) or any(not isinstance(v, str) or len(v) > (1000 if k == 'country' else 500)
                                             for k, v in filters.items()):
        raise ValueError('Некорректный фильтр.')
    exact = ('engine', 'language', 'device', 'region', 'city')
    countries = {item.strip().upper() for item in filters.get('country', '').split(',') if item.strip()}
    return [row for row in rows
            if (not countries or row['country'] in countries)
            and all(not filters.get(k) or row[k].casefold() == filters[k].casefold() for k in exact)
            and filters.get('query', '').casefold() in row['query'].casefold()
            and (not filters.get('after') or row['date'] >= filters['after'])
            and (not filters.get('before') or row['date'] <= filters['before'])]

def select_rows(rows, filters, weights):
    return [scored(row, weights) for row in filtered_rows(rows, filters)]


def summarize_countries(rows):
    totals = {}
    for row in rows:
        counts = totals.setdefault(row['country'], {'rows': 0, 'scored': 0, 'sources': set()})
        counts['rows'] += 1
        counts['scored'] += row['score'] is not None
        counts['sources'].add((row['engine'], row['source'].casefold()))
    return [{'country': country, 'rows': counts['rows'], 'scored': counts['scored'], 'sources': len(counts['sources'])}
            for country, counts in sorted(totals.items())]


def draft_project(rows, selection):
    if type(selection) is not int or not 0 <= selection < len(rows):
        raise ValueError('Выберите наблюдение из результатов исследования.')
    row = rows[selection]
    title = ' '.join(row['query'].split())[:240].strip()
    name = title[:133].rstrip() + ' · ' + row['country']
    draft = project(name, '', '#192125', '#ffc678', [block('header', title), block('hero', title)])
    draft.update(title=title, lang=row['language'], motion=False,
                 organization={'geo': row['country'], 'topic': title[:100]})
    return draft


def spreadsheet_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


def export_csv(rows):
    output = StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(REPORT_FIELDS)
    for row in rows:
        writer.writerow(spreadsheet_cell(row.get(key)) for key in REPORT_FIELDS)
    return output.getvalue().encode('utf-8-sig')


def export_excel(dataset, rows, filters, weights, source=None):
    try:
        from xlsxwriter import Workbook
    except ImportError as exc:
        raise ValueError('Для экспорта Excel установите зависимости из requirements-code.txt.') from exc
    output = BytesIO()
    with Workbook(output, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False}) as workbook:
        heading = workbook.add_format({'bold': True, 'bg_color': '#E6EBF7'})
        table = workbook.add_worksheet('Наблюдения')
        table.write_row(0, 0, REPORT_FIELDS, heading)
        table.freeze_panes(1, 0)
        table.set_column(0, len(REPORT_FIELDS) - 1, 15)
        table.set_column(3, 4, 42)
        for index, row in enumerate(rows, 1):
            table.write_row(index, 0, [row.get(key) for key in REPORT_FIELDS])
        table.autofilter(0, 0, len(rows), len(REPORT_FIELDS) - 1)
        summary = workbook.add_worksheet('Сравнение GEO')
        summary.write_row(0, 0, ('GEO', 'Наблюдения', 'С оценкой', 'Источники'), heading)
        summary.set_column(0, 3, 16)
        for index, record in enumerate(summarize_countries(rows), 1):
            summary.write_row(index, 0, [record[k] for k in ('country', 'rows', 'scored', 'sources')])
        settings = workbook.add_worksheet('Параметры')
        settings.set_column(0, 0, 25)
        settings.set_column(1, 1, 48)
        settings.write_row(0, 0, ('Исследование', dataset), heading)
        offset = 2
        if source:
            settings.write_row(offset, 0, ('Источник отчёта', 'Значение'), heading)
            for key in ('provider', 'target', 'start', 'end', 'country', 'device', 'query', 'region_id', 'language'):
                if source.get(key):
                    offset += 1
                    settings.write_row(offset, 0, (key, source[key]))
            offset += 2
        settings.write_row(offset, 0, ('Активный фильтр', 'Значение'), heading)
        applied = [(key, filters[key]) for key in FILTER_FIELDS if filters.get(key)]
        for index, entry in enumerate(applied, offset + 1):
            settings.write_row(index, 0, entry)
        row = len(applied) + offset + 2
        settings.write_row(row, 0, ('Фактор Opportunity Score', 'Вес'), heading)
        for index, factor in enumerate(FACTORS, row + 1):
            settings.write_row(index, 0, (factor, weights[factor]))
    return output.getvalue()
