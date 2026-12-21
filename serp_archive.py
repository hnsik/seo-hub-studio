"""Project-scoped SERP evidence supplied by the user."""
from base64 import b64decode
from binascii import Error as Base64Error
from collections import Counter
from datetime import UTC, date, datetime
import json
import re
from urllib.parse import urlsplit
from uuid import uuid4

from backup import media_type
from rank_tracker import DEVICES, ENGINES
from render import LANG, external

IMAGE_LIMIT = 8 * 1024 * 1024
REQUEST_LIMIT = 12 * 1024 * 1024
PAGE_SIZE = 20
KINDS = ('organic', 'ad', 'feature', 'other')
IMAGE_TYPES = {'png': 'image/png', 'jpg': 'image/jpeg', 'webp': 'image/webp'}


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS serp_archive(
        id TEXT PRIMARY KEY, project TEXT NOT NULL, day TEXT NOT NULL, created TEXT NOT NULL,
        search_key TEXT NOT NULL, info TEXT NOT NULL, results TEXT NOT NULL,
        image_type TEXT NOT NULL, image BLOB NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS serp_archive_order ON serp_archive(project,day DESC,created DESC)')


def string(data, key, limit):
    value = data.get(key, '')
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'Проверьте поле {key}.')
    return value.strip()


def metadata(data):
    values = {key: string(data, key, limit) for key, limit in
              [('engine', 12), ('geo', 120), ('language', 24), ('device', 10),
               ('query', 500), ('day', 10), ('source', 180)]}
    if values['engine'] not in ENGINES or values['device'] not in DEVICES or not LANG.fullmatch(values['language']):
        raise ValueError('Проверьте поисковик, код языка и устройство.')
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', values['day']):
        raise ValueError('Используйте дату ГГГГ-ММ-ДД.')
    date.fromisoformat(values['day'])
    return values


def parse_results(value):
    if not isinstance(value, str) or len(value) > 132_000:
        raise ValueError('Добавьте не более 50 результатов выдачи.')
    seen = set()
    items = []
    for index, line in enumerate(value.splitlines(), start=1):
        if not line.strip():
            continue
        parts = [part.strip() for part in line.split('|', 3)]
        if len(parts) < 3 or len(items) == 50:
            raise ValueError(f'Строка {index}: формат «позиция | URL | тип | заголовок». Допустимо до 50 строк.')
        position, url, kind = parts[:3]
        title = parts[3] if len(parts) == 4 else ''
        if not re.fullmatch(r'[1-9][0-9]{0,3}', position) or not external(url) or len(url) > 2000:
            raise ValueError(f'Строка {index}: укажите позицию и полный URL HTTP(S).')
        number = int(position)
        if number in seen or kind not in KINDS or len(title) > 500:
            raise ValueError(f'Строка {index}: проверьте уникальность позиции, тип и длину заголовка.')
        seen.add(number)
        items.append(dict(position=number, url=url, kind=kind, title=title,
                          domain=urlsplit(url).hostname.casefold().rstrip('.')))
    return sorted(items, key=lambda row: row['position'])


def decode_image(value):
    if not isinstance(value, str) or len(value) > (IMAGE_LIMIT + 2) // 3 * 4:
        raise ValueError('Снимок не должен превышать 8 МиБ.')
    if not value:
        return '', b''
    try:
        raw = b64decode(value, validate=True)
        extension = media_type(raw)
    except (Base64Error, ValueError) as exc:
        raise ValueError('Выберите снимок PNG, JPEG или WebP.') from exc
    if extension not in IMAGE_TYPES or len(raw) > IMAGE_LIMIT:
        raise ValueError('Выберите снимок PNG, JPEG или WebP до 8 МиБ.')
    return extension, raw


def create(db, project, data):
    values = metadata(data)
    results = parse_results(data.get('results', ''))
    extension, image = decode_image(data.get('image', ''))
    if not results and not image:
        raise ValueError('Добавьте изображение или результаты выдачи.')
    info = dict(values, id=uuid4().hex, result_count=len(results), image_type=extension)
    db.execute('INSERT INTO serp_archive VALUES (?,?,?,?,?,?,?,?,?)',
               (info['id'], project, values['day'], datetime.now(UTC).isoformat(),
                values['query'].casefold(), json.dumps(info, ensure_ascii=False),
                json.dumps(results, ensure_ascii=False), extension, image))
    return info


def listing(db, project, query, offset):
    if (not isinstance(query, str) or len(query) > 500 or type(offset) is not int
        or not 0 <= offset <= 1_000_000):
        raise ValueError('Проверьте поисковый фильтр.')
    params = (project, query.strip().casefold())
    total = db.execute('SELECT count(*) FROM serp_archive WHERE project=? AND instr(search_key,?)', params).fetchone()[0]
    # Multiple writes can share one Windows clock tick. Use the same SQLite
    # insertion order in the list, previous-record lookup and period cutoff.
    rows = db.execute('''SELECT info FROM serp_archive WHERE project=? AND instr(search_key,?)
                         ORDER BY day DESC,created DESC,rowid DESC LIMIT ? OFFSET ?''', (*params, PAGE_SIZE, offset))
    return dict(total=total, items=[json.loads(row['info']) for row in rows])


def archive_row(db, project, ident, columns):
    if not isinstance(ident, str) or not re.fullmatch(r'[a-f0-9]{32}', ident):
        raise ValueError('Выберите снимок выдачи.')
    row = db.execute(f'SELECT {columns} FROM serp_archive WHERE project=? AND id=?', (project, ident)).fetchone()
    if row is None:
        raise KeyError('Снимок выдачи не найден.')
    return row


def organic_positions(results):
    positions = {}
    for item in results:
        if item['kind'] == 'organic':
            positions.setdefault(item['url'], item['position'])
    return positions


def compare_previous(db, project, current, row, results):
    if not results:
        return None
    previous = db.execute("""
        SELECT info,results FROM serp_archive
        WHERE project=? AND search_key=? AND (day,created,rowid)<(?,?,?)
          AND json_extract(info,'$.engine')=? AND json_extract(info,'$.geo')=?
          AND json_extract(info,'$.language')=? AND json_extract(info,'$.device')=?
          AND json_extract(info,'$.source')=? AND json_extract(info,'$.result_count')>0
        ORDER BY day DESC,created DESC,rowid DESC LIMIT 1
    """, (project, current['query'].casefold(), row['day'], row['created'], row['sequence'],
          *(current[key] for key in ('engine', 'geo', 'language', 'device', 'source')))).fetchone()
    if previous is None:
        return None
    first = organic_positions(json.loads(previous['results']))
    latest = organic_positions(results)
    changes = [dict(url=url, before=first.get(url), after=latest.get(url))
               for url in dict.fromkeys([*latest, *first]) if first.get(url) != latest.get(url)]
    return dict(day=json.loads(previous['info'])['day'], changes=changes)


def detail(db, project, ident):
    row = archive_row(db, project, ident, 'day,created,rowid AS sequence,info,results')
    current = json.loads(row['info'])
    results = json.loads(row['results'])
    domains = Counter(item['domain'] for item in results if item['kind'] == 'organic')
    types = Counter(item['kind'] for item in results)
    return dict(current, results=results, organic_domains=dict(domains.most_common()),
                types={kind: types[kind] for kind in KINDS},
                comparison=compare_previous(db, project, current, row, results))


def screenshot(db, project, ident):
    row = archive_row(db, project, ident, 'image_type,image')
    if not row['image_type']:
        raise KeyError('Изображение не добавлено.')
    return row['image'], IMAGE_TYPES[row['image_type']]


def period(db, project, ident, start):
    """Compare matching observations up to this exact record, including same-day captures."""
    row = archive_row(db, project, ident, 'day,created,rowid AS sequence,info')
    info = json.loads(row['info'])
    if start == '':
        start = '0001-01-01'
    if (not isinstance(start, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', start)
            or date.fromisoformat(start) > date.fromisoformat(row['day'])):
        raise ValueError('Начальная дата должна быть не позднее снимка.')
    if not info['result_count']:
        raise ValueError('В выбранном снимке нет таблицы результатов.')
    observations = db.execute("""
        SELECT day,results FROM serp_archive
        WHERE project=? AND search_key=? AND day>=? AND (day,created,rowid)<=(?,?,?)
          AND json_extract(info,'$.engine')=? AND json_extract(info,'$.geo')=?
          AND json_extract(info,'$.language')=? AND json_extract(info,'$.device')=?
          AND json_extract(info,'$.source')=? AND json_extract(info,'$.result_count')>0
        ORDER BY day DESC,created DESC,rowid DESC LIMIT 501
    """, (project, info['query'].casefold(), start, row['day'], row['created'], row['sequence'],
          *(info[key] for key in ('engine', 'geo', 'language', 'device', 'source'))))
    domains, days, types = {}, set(), Counter()
    count = 0
    for observation in observations:
        count += 1
        if count > 500:
            raise ValueError('В периоде более 500 снимков. Выберите более позднюю начальную дату.')
        day = observation['day']
        days.add(day)
        results = json.loads(observation['results'])
        types.update(item['kind'] for item in results)
        seen = set()
        for item in results:
            domain, pos = item['domain'], item['position']
            if item['kind'] != 'organic' or domain in seen:
                continue
            seen.add(domain)
            entry = domains.setdefault(domain, dict(domain=domain, best=pos, appearances=0, top10=0,
                                                     last_seen=day, after=None, leader=''))
            entry.update(best=min(entry['best'], pos), appearances=entry['appearances'] + 1,
                         top10=entry['top10'] + int(pos <= 10), first_seen=day, before=pos, first_index=count)
            if count == 1:
                entry.update(after=pos, leader=item['url'])
    for entry in domains.values():
        if entry.pop('first_index') != count:
            entry['before'] = None
        entry['delta'] = entry['before'] - entry['after'] if entry['before'] and entry['after'] else None
    return dict(start=min(days), end=max(days), count=count, days=len(days), rows=list(domains.values()),
                types={kind: types[kind] for kind in KINDS})
