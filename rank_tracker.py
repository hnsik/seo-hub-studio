"""Manually imported SERP snapshots. Each series has one observation per day."""
import csv
from datetime import date
from io import StringIO
import re
from urllib.parse import urlsplit, urlunsplit

from telegram_events import observe

CSV_LIMIT = 1_048_576
FIELDS = ('date', 'engine', 'geo', 'language', 'device', 'query', 'domain', 'target_url', 'position', 'result_url')
CONTEXT = FIELDS[1:8]
ENGINES = {'google', 'yandex', 'bing'}
DEVICES = {'desktop', 'mobile', 'tablet'}
SERIES_PAGE = 30
HISTORY_PAGE = 60


def create_tables(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS rank_series(
            id INTEGER PRIMARY KEY, project TEXT NOT NULL, engine TEXT NOT NULL,
            geo TEXT NOT NULL, language TEXT NOT NULL, device TEXT NOT NULL,
            query TEXT NOT NULL, domain TEXT NOT NULL, target_url TEXT NOT NULL,
            UNIQUE(project,engine,geo,language,device,query,domain,target_url)
        );
        CREATE TABLE IF NOT EXISTS rank_snapshots(
            series INTEGER NOT NULL, day TEXT NOT NULL, position INTEGER, result_url TEXT NOT NULL,
            PRIMARY KEY(series,day)
        );
    ''')


def hostname(value):
    try:
        host = value.rstrip('.').encode('idna').decode('ascii').lower()
    except UnicodeError as exc:
        raise ValueError('Укажите корректный домен.') from exc
    if len(host) > 253 or '.' not in host or not all(
        re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in host.split('.')
    ):
        raise ValueError('Укажите домен без протокола и пути.')
    return host


def result_address(value, domain):
    if not value:
        return ''
    if len(value) > 2048 or '\\' in value or any(char.isspace() or ord(char) < 32 for char in value):
        raise ValueError('Некорректный адрес страницы.')
    parts = urlsplit(value)
    if parts.scheme not in {'http', 'https'} or not parts.hostname or parts.username is not None:
        raise ValueError('Укажите полный адрес страницы HTTP или HTTPS.')
    host = hostname(parts.hostname)
    if host != domain and not host.endswith('.' + domain):
        raise ValueError('Страница должна принадлежать указанному домену.')
    port = parts.port
    if port and port != {'http': 80, 'https': 443}[parts.scheme]:
        host += ':' + str(port)
    return urlunsplit((parts.scheme, host, parts.path or '/', parts.query, ''))


def parse_row(row):
    day, engine, geo, language, device, query, domain, target, position, result = (
        row[key].strip() for key in FIELDS)
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', day):
        raise ValueError('Укажите дату в формате ГГГГ-ММ-ДД.')
    date.fromisoformat(day)
    engine, language, device = engine.lower(), language.lower(), device.lower()
    geo = ' '.join(geo.split())
    if re.fullmatch(r'[a-zA-Z]{2}', geo):
        geo = geo.upper()
    query = ' '.join(query.split()).casefold()
    if engine not in ENGINES or device not in DEVICES:
        raise ValueError('Выберите google, yandex или bing и desktop, mobile или tablet.')
    if not re.fullmatch(r'[a-z]{2,8}(?:-[a-z0-9]{1,8}){0,3}', language):
        raise ValueError('Укажите язык, например ru или en-US.')
    if not 1 <= len(geo) <= 80 or not 1 <= len(query) <= 300:
        raise ValueError('Укажите GEO и запрос.')
    domain = hostname(domain)
    target = result_address(target, domain)
    result = result_address(result, domain)
    if position:
        if not re.fullmatch(r'[0-9]{1,4}', position) or int(position) not in range(1, 1001) or not result:
            raise ValueError('Для найденной позиции (1–1000) укажите URL результата.')
        rank = int(position)
    else:
        if result:
            raise ValueError('Оставьте URL результата пустым, если домен не найден.')
        rank = None
    return (engine, geo, language, device, query, domain, target), (day, rank, result)


def import_csv(db, project, raw, *, notifications=False):
    imported = {}
    try:
        reader = csv.DictReader(StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
        if len(reader.fieldnames or []) != len(FIELDS) or set(reader.fieldnames) != set(FIELDS):
            raise ValueError('Используйте заголовки из образца CSV.')
        for index, row in enumerate(reader):
            try:
                if index >= 3000:
                    raise ValueError('Можно импортировать до 3000 строк за раз.')
                if None in row or None in row.values():
                    raise ValueError('Неверное число полей.')
                context, observation = parse_row(row)
                key = (context, observation[0])
                if key in imported and imported[key] != observation:
                    raise ValueError('В файле две разные позиции для одной серии и даты.')
                imported[key] = observation
            except ValueError as exc:
                raise ValueError(f'Строка {reader.line_num}: {exc}') from exc
    except (UnicodeError, csv.Error) as exc:
        raise ValueError('Ожидается CSV UTF-8 с запятой в роли разделителя.') from exc
    if not imported:
        raise ValueError('В CSV нет наблюдений.')
    identities = {}
    previous = {}
    fields = ','.join(CONTEXT)
    select = ' AND '.join(f'{key}=?' for key in CONTEXT)
    for (context, _), (day, rank, result) in imported.items():
        if context not in identities:
            db.execute(f'INSERT OR IGNORE INTO rank_series (project,{fields}) VALUES (?,?,?,?,?,?,?,?)',
                       (project, *context))
            identities[context] = db.execute(f'SELECT id FROM rank_series WHERE project=? AND {select}',
                                             (project, *context)).fetchone()['id']
            if notifications:
                ident = identities[context]
                observed = latest_positions(db, ident)
                previous[ident] = tuple(observed[0]) if observed else None
        db.execute('''INSERT INTO rank_snapshots VALUES (?,?,?,?)
                      ON CONFLICT(series,day) DO UPDATE SET position=excluded.position,result_url=excluded.result_url''',
                   (identities[context], day, rank, result))
    if notifications:
        for ident, earlier in previous.items():
            notify_rank_change(db, project, ident, earlier)
    return len(imported)


def latest_positions(db, ident):
    return db.execute('SELECT day,position FROM rank_snapshots WHERE series=? ORDER BY day DESC LIMIT 2',
                      (ident,)).fetchall()


def notify_rank_change(db, project, ident, earlier):
    rows = latest_positions(db, ident)
    recent = tuple(rows[0])
    if recent == earlier or len(rows) < 2:
        return
    day, rank = recent
    prior_rank = rows[1]['position']
    significant = rank != prior_rank and (rank is None or prior_rank is None or abs(rank - prior_rank) >= 5)
    key = f'{day}/{rank}/{prior_rank}' if significant else ''
    observe(db, 'rank', (project, ident), key, project)


def page_offset(offset):
    if type(offset) is not int or not 0 <= offset <= 1_000_000:
        raise ValueError('Некорректная страница.')
    return offset


def series_list(db, project, offset):
    offset = page_offset(offset)
    total = db.execute('SELECT count(*) FROM rank_series WHERE project=?', (project,)).fetchone()[0]
    rows = db.execute('SELECT * FROM rank_series WHERE project=? ORDER BY id LIMIT ? OFFSET ?',
                      (project, SERIES_PAGE, offset))
    return dict(total=total, series=[dict(row) for row in rows])


def history(db, project, ident, offset):
    offset = page_offset(offset)
    if type(ident) is not int or not 1 <= ident <= 9_223_372_036_854_775_807:
        raise ValueError('Выберите серию.')
    if not db.execute('SELECT 1 FROM rank_series WHERE id=? AND project=?', (ident, project)).fetchone():
        raise KeyError('Серия не найдена.')
    best, total = db.execute('SELECT min(position),count(*) FROM rank_snapshots WHERE series=?', (ident,)).fetchone()
    latest = [dict(row) for row in db.execute(
        'SELECT day,position,result_url FROM rank_snapshots WHERE series=? ORDER BY day DESC LIMIT 2', (ident,))]
    current = latest[0]['position'] if latest else None
    previous = latest[1]['position'] if len(latest) > 1 else None
    positions = list(db.execute('''SELECT day,position,result_url FROM rank_snapshots
                                  WHERE series=? ORDER BY day DESC LIMIT ? OFFSET ?''',
                                (ident, HISTORY_PAGE + 1, offset)))
    rows = []
    for index, row in enumerate(positions[:HISTORY_PAGE]):
        older = positions[index + 1] if index + 1 < len(positions) else None
        previous_url = older['result_url'] if older else ''
        observed_url = row['result_url']
        event = ''
        if observed_url != previous_url:
            event = 'changed' if observed_url and previous_url else 'appeared' if observed_url else 'disappeared'
        rows.append(dict(row, event=event, previous_url=previous_url if event else ''))
    return dict(total=total, latest=latest, best=best, rows=rows,
                change=previous - current if previous is not None and current is not None else None)
