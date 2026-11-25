"""Local GEO datasets with source provenance and transparent scoring."""
import csv
from datetime import date
from io import StringIO
import json
from math import isfinite, log10
import re
from uuid import uuid4

from render import LANG

REQUIRED = ('country', 'language', 'engine', 'query', 'source', 'date')
FACTORS = ('demand', 'trend', 'competition', 'content', 'gap', 'difficulty')
SERP_FACTORS = ('serp_quality', 'serp_intent', 'serp_strength', 'serp_links', 'serp_coverage', 'serp_technical')
OPTIONAL = ('region', 'city', 'device', 'volume', 'trend', 'competition', 'content',
            'gap', 'difficulty', 'competitors', 'legal', 'seed_query', 'relation', 'interest', 'interest_scale') + SERP_FACTORS
FIELDS = REQUIRED + OPTIONAL
MAX_ROWS = 2000
LIMIT = 2 * 1024 * 1024

def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS research (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, body TEXT NOT NULL
    )''')

def list_datasets(db):
    return [dict(row) for row in db.execute('SELECT id,name FROM research ORDER BY rowid DESC')]

def get_dataset(db, ident):
    row = db.execute('SELECT * FROM research WHERE id=?', (ident,)).fetchone()
    if not row:
        raise KeyError('Исследование не найдено.')
    return dict(id=row['id'], name=row['name'], rows=json.loads(row['body']))

def save_dataset(db, name, rows):
    if not isinstance(name, str) or not name.strip() or len(name) > 140:
        raise ValueError('Укажите название исследования длиной до 140 символов.')
    ident = uuid4().hex
    db.execute('INSERT INTO research VALUES (?,?,?)', (ident, name.strip(), json.dumps(rows, ensure_ascii=False)))
    return dict(id=ident, name=name.strip(), rows=rows)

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
        date.fromisoformat(row['date'])
    except ValueError as exc:
        raise ValueError('указана несуществующая дата') from exc
    row['relation'] = row['relation'].lower()
    if row['relation'] not in {'', 'direct', 'suggestion', 'related'}:
        raise ValueError('relation: direct, suggestion или related')
    if row['relation'] in {'suggestion', 'related'} and not row['seed_query']:
        raise ValueError('для подсказок и связанных запросов укажите исходную фразу в seed_query')
    if row['interest'] and not row['interest_scale']:
        raise ValueError('для индекса интереса укажите общую шкалу в interest_scale')
    for field in ('volume', 'competitors', 'trend', 'competition', 'content', 'gap', 'difficulty',
                  'interest', *SERP_FACTORS):
        value = row[field]
        if not value:
            row[field] = None
            continue
        if field in {'volume', 'competitors'}:
            if not re.fullmatch(r'\d{1,12}', value):
                raise ValueError(f'{field} должно быть целым неотрицательным числом')
            row[field] = int(value)
            continue
        try:
            number = float(value)
        except ValueError as exc:
            raise ValueError(f'{field} должно быть числом') from exc
        lower, upper = (-100, 100) if field == 'trend' else (0, 100)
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
    if not isinstance(filters, dict) or any(not isinstance(v, str) or len(v) > 500 for v in filters.values()):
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


def spreadsheet_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


def export_csv(rows):
    output = StringIO(newline='')
    writer = csv.writer(output)
    columns = FIELDS + ('score', 'coverage')
    writer.writerow(columns)
    for row in rows:
        writer.writerow(spreadsheet_cell(row.get(key)) for key in columns)
    return output.getvalue().encode('utf-8-sig')
