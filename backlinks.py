"""Dated backlink reports. Absence is conclusive only in a complete report."""
import csv
from datetime import UTC, date, datetime
from hashlib import sha256
from io import StringIO
import json
import re
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from render import external
from research import spreadsheet_cell

LIMIT = 2 * 1024 * 1024
MAX_ROWS = 3000
PAGE_SIZE = 50
COLUMNS = ('source_url', 'target_url', 'anchor', 'rel')
STATES = {'all', 'current', 'new', 'lost', 'observed_new', 'unconfirmed'}


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS backlink_reports(
        id TEXT PRIMARY KEY, project TEXT NOT NULL, provider TEXT NOT NULL, scope TEXT NOT NULL,
        day TEXT NOT NULL, created TEXT NOT NULL, complete INTEGER NOT NULL,
        checksum TEXT NOT NULL, total INTEGER NOT NULL, body TEXT NOT NULL,
        UNIQUE(project,provider,scope,day,complete,checksum)
    )''')
    db.execute('''CREATE INDEX IF NOT EXISTS backlink_history
                  ON backlink_reports(project,provider,scope,day DESC,created DESC)''')


def report_name(data, key):
    value = data.get(key, '')
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 180:
        raise ValueError('Укажите источник и область выгрузки.')
    return value.strip()


def address(value):
    if len(value) > 2000 or not external(value):
        raise ValueError('Укажите полный URL HTTP(S) без учётных данных.')
    parts = urlsplit(value)
    try:
        host = parts.hostname.rstrip('.').encode('idna').decode('ascii').lower()
        port = parts.port
    except (UnicodeError, ValueError) as exc:
        raise ValueError('Некорректный адрес ссылки.') from exc
    if not host:
        raise ValueError('URL должен содержать домен.')
    if ':' in host:
        host = '[' + host + ']'
    if port is not None and port != {'http': 80, 'https': 443}[parts.scheme]:
        host += f':{port}'
    return urlunsplit((parts.scheme, host, parts.path or '/', parts.query, ''))


def read_csv(raw):
    groups = {}
    try:
        reader = csv.DictReader(StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
        columns = reader.fieldnames or []
        if len(columns) != len(set(columns)) or not set(COLUMNS[:2]) <= set(columns) or set(columns) - set(COLUMNS):
            raise ValueError('Используйте колонки source_url,target_url и при необходимости anchor,rel.')
        for number, row in enumerate(reader, start=1):
            try:
                if number > MAX_ROWS:
                    raise ValueError('Допустимо до 3000 строк.')
                if None in row or None in row.values():
                    raise ValueError('Неверное число полей.')
                source, target = (address(row[key].strip()) for key in COLUMNS[:2])
                anchor, rel = (row.get(key, '').strip() for key in COLUMNS[2:])
                if len(anchor) > 500 or len(rel) > 160:
                    raise ValueError('Проверьте длину текста ссылки и rel.')
                pair = groups.setdefault((source, target), {'anchors': set(), 'rels': set()})
                if anchor:
                    pair['anchors'].add(anchor)
                pair['rels'].update(rel.lower().split())
            except ValueError as exc:
                raise ValueError(f'Строка {reader.line_num}: {exc}') from exc
    except (UnicodeError, csv.Error) as exc:
        raise ValueError('Ожидается CSV UTF-8 с запятой в роли разделителя.') from exc
    return [dict(source_url=source, target_url=target, anchors=sorted(pair['anchors']), rels=sorted(pair['rels']))
            for (source, target), pair in sorted(groups.items())]


def import_report(db, project, params, raw):
    provider = report_name(params, 'provider')
    scope = report_name(params, 'scope')
    day = params.get('day', '')
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', day):
        raise ValueError('Укажите дату отчёта.')
    date.fromisoformat(day)
    complete = params.get('complete') == '1'
    rows = read_csv(raw)
    if not rows and not complete:
        raise ValueError('Пустой отчёт можно сохранить как полный снимок.')
    body = json.dumps(rows, ensure_ascii=False)
    checksum = sha256(body.encode()).hexdigest()
    ident = uuid4().hex
    db.execute('''INSERT OR IGNORE INTO backlink_reports VALUES (?,?,?,?,?,?,?,?,?,?)''',
               (ident, project, provider, scope, day, datetime.now(UTC).isoformat(), complete, checksum, len(rows), body))
    row = db.execute('''SELECT id,total FROM backlink_reports
                        WHERE project=? AND provider=? AND scope=? AND day=? AND complete=? AND checksum=?''',
                     (project, provider, scope, day, complete, checksum)).fetchone()
    return dict(id=row['id'], total=row['total'], repeated=ident != row['id'])


def listing(db, project, offset):
    if type(offset) is not int or not 0 <= offset <= 1_000_000:
        raise ValueError('Некорректная страница.')
    total = db.execute('SELECT count(*) FROM backlink_reports WHERE project=?', (project,)).fetchone()[0]
    rows = db.execute('''SELECT id,provider,scope,day,complete,total FROM backlink_reports WHERE project=?
                         ORDER BY day DESC,created DESC,id DESC LIMIT 20 OFFSET ?''', (project, offset))
    return dict(total=total, reports=[dict(row) for row in rows])


def compared_rows(db, project, ident):
    if not isinstance(ident, str) or not re.fullmatch(r'[a-f0-9]{32}', ident):
        raise ValueError('Выберите отчёт.')
    current = db.execute('SELECT * FROM backlink_reports WHERE project=? AND id=?', (project, ident)).fetchone()
    if current is None:
        raise KeyError('Отчёт не найден.')
    previous = db.execute('''SELECT body,complete,day FROM backlink_reports
        WHERE project=? AND provider=? AND scope=? AND day<?
        ORDER BY day DESC,created DESC,id DESC LIMIT 1''',
        (project, current['provider'], current['scope'], current['day'])).fetchone()
    current_rows = json.loads(current['body'])
    previous_rows = json.loads(previous['body']) if previous else []
    now = {(row['source_url'], row['target_url']) for row in current_rows}
    prior = {(row['source_url'], row['target_url']) for row in previous_rows}
    appeared = 'new' if previous and previous['complete'] else 'observed_new'
    gone = 'lost' if current['complete'] else 'unconfirmed'
    result = [dict(row, state='current' if not previous or (row['source_url'], row['target_url']) in prior else appeared)
              for row in current_rows]
    result.extend(dict(row, state=gone) for row in previous_rows
                  if (row['source_url'], row['target_url']) not in now)
    metadata = {key: current[key] for key in ('provider', 'scope', 'day', 'complete')}
    return metadata, previous['day'] if previous else None, result


def view(db, project, ident, state, query, offset):
    if (not isinstance(state, str) or state not in STATES or not isinstance(query, str) or len(query) > 500
        or type(offset) is not int or not 0 <= offset <= 1_000_000):
        raise ValueError('Проверьте фильтры отчёта.')
    report, baseline, rows = compared_rows(db, project, ident)
    counts = dict.fromkeys(STATES - {'all'}, 0)
    for row in rows:
        counts[row['state']] += 1
    needle = query.strip().casefold()
    selection = [row for row in rows if (state == 'all' or row['state'] == state)
                 and needle in ' '.join((row['source_url'], row['target_url'], *row['anchors'])).casefold()]
    return dict(report=report, baseline=baseline, counts=counts, total=len(selection),
                rows=selection[offset:offset + PAGE_SIZE])


def export(db, project, ident):
    report, baseline, rows = compared_rows(db, project, ident)
    output = StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(('provider', 'scope', 'date', 'baseline_date', 'complete', 'state', *COLUMNS))
    for row in rows:
        values = (report['provider'], report['scope'], report['day'], baseline, report['complete'], row['state'],
                  row['source_url'], row['target_url'], ' | '.join(row['anchors']), ' '.join(row['rels']))
        writer.writerow(spreadsheet_cell(value) for value in values)
    return output.getvalue().encode('utf-8-sig')
