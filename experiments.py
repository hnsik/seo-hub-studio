"""Project-scoped comparisons of independently observed binary outcomes."""
from datetime import UTC, date, datetime
from hashlib import sha256
import json
from math import hypot, sqrt

from storage import Conflict


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS experiments (
        project TEXT NOT NULL, digest TEXT NOT NULL, created TEXT NOT NULL,
        report TEXT NOT NULL, PRIMARY KEY(project, digest)
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS experiment_plans (
        trial TEXT PRIMARY KEY, project TEXT NOT NULL, plan TEXT NOT NULL
    )''')


def integer(data, key, minimum, maximum):
    value = data.get(key)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f'Поле «{key}» должно содержать целое число от {minimum} до {maximum}.')
    return value


def outcome(data):
    if not isinstance(data, dict):
        raise ValueError('Укажите данные каждого варианта.')
    visitors = integer(data, 'visitors', 1, 10**9)
    events = integer(data, 'events', 0, visitors)
    rate = events / visitors
    # Wilson score interval, including samples containing zero or all successes.
    z = 1.959963984540054
    scale = 1 + z*z / visitors
    center = (rate + z*z / (2*visitors)) / scale
    radius = z * sqrt((rate*(1-rate) + z*z / (4*visitors)) / visitors) / scale
    return dict(visitors=visitors, events=events, rate=rate,
                low=max(0, center-radius), high=min(1, center+radius))


def settings(data):
    try:
        start = date.fromisoformat(data['start'])
        end = date.fromisoformat(data['end'])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('Укажите начало и конец наблюдения.') from exc
    if start > end:
        raise ValueError('Дата окончания должна быть не раньше начала наблюдения.')
    metric = data.get('metric')
    if metric not in ('conversion', 'click', 'fast'):
        raise ValueError('Выберите метрику.')
    dimension = data.get('dimension')
    if dimension not in ('colors', 'layout', 'fonts', 'navigation', 'images', 'mobile', 'speed'):
        raise ValueError('Выберите предмет сравнения.')
    minimum = integer(data, 'minimum', 30, 10**9)
    split = integer(data, 'split', 1, 99)
    return dict(start=start.isoformat(), end=end.isoformat(), metric=metric, dimension=dimension,
                minimum=minimum, split=split)


def compare(data, today):
    plan = settings(data)
    if plan['start'] > today.isoformat():
        raise ValueError('Проверьте начало наблюдения.')
    minimum, split = plan['minimum'], plan['split']
    a, b = outcome(data.get('a')), outcome(data.get('b'))
    # Newcombe's interval for the difference of two independent proportions.
    delta = b['rate'] - a['rate']
    low = delta - hypot(b['rate'] - b['low'], a['high'] - a['rate'])
    high = delta + hypot(b['high'] - b['rate'], a['rate'] - a['low'])
    total = a['visitors'] + b['visitors']
    expected = split / 100
    imbalance = abs(a['visitors'] - total*expected) > 3*sqrt(total*expected*(1-expected))
    if min(a['visitors'], b['visitors']) < minimum:
        status = 'small'
    elif plan['end'] >= today.isoformat():
        status = 'active'
    elif imbalance:
        status = 'imbalance'
    elif low > 0:
        status = 'b'
    elif high < 0:
        status = 'a'
    else:
        status = 'uncertain'
    return dict(plan, a=a, b=b, delta=delta, low=low, high=high, status=status,
                actual=a['visitors']/total, imbalance=imbalance)


def record(db, data):
    now = datetime.now(UTC)
    report = compare(data, now.date())
    db.execute('BEGIN IMMEDIATE')
    for key, project in projects(db, data).items():
        report[key].update(project)
    return save_report(db, report, now)


def projects(db, data):
    if not all(isinstance(data.get(key), dict) for key in ('a', 'b')):
        raise ValueError('Выберите варианты A и B.')
    if data['a'].get('id') == data['b'].get('id'):
        raise ValueError('Выберите два разных проекта.')
    selected = {}
    for key in ('a', 'b'):
        item = data[key]
        if not isinstance(item.get('id'), str):
            raise ValueError('Выберите проект.')
        row = db.execute('SELECT id,name,revision FROM projects WHERE id=?', (item['id'],)).fetchone()
        if not row or type(item.get('revision')) is not int or row['revision'] != item['revision']:
            raise Conflict('Версия проекта изменилась. Откройте сравнение заново.')
        selected[key] = dict(row)
    return selected


def save_report(db, report, now):
    payload = json.dumps(report, ensure_ascii=False, sort_keys=True)
    digest = sha256(payload.encode()).hexdigest()
    project = report['a']['id']
    db.execute('INSERT OR IGNORE INTO experiments VALUES (?,?,?,?)', (project, digest, now.isoformat(), payload))
    created = db.execute('SELECT created FROM experiments WHERE project=? AND digest=?',
                         (project, digest)).fetchone()['created']
    return dict(report, created=created)


def history(db, project):
    rows = db.execute('''SELECT report,created FROM experiments WHERE project=?
                         ORDER BY created DESC,rowid DESC LIMIT 100''', (project,))
    return [dict(json.loads(row['report']), created=row['created']) for row in rows]


def read_observations(payload, metric, start, end):
    """Aggregate one first-visit observation per pseudonym, without storing the file."""
    import csv
    from io import StringIO

    if metric not in ('conversion', 'click', 'fast'):
        raise ValueError('Выберите метрику.')
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        text = payload.decode('utf-8-sig')
    except (TypeError, ValueError) as exc:
        raise ValueError('Проверьте даты и кодировку UTF-8.') from exc
    value_column = 'load_ms' if metric == 'fast' else metric
    reader = csv.reader(StringIO(text, newline=''), strict=True)
    counts = {key: dict(visitors=0, events=0) for key in ('a', 'b')}
    seen = set()
    try:
        columns = ['date', 'visitor', 'variant', value_column]
        if next(reader, None) != columns:
            raise ValueError('Ожидается строка заголовков ' + ','.join(columns))
        for row in reader:
            if len(row) != 4:
                raise ValueError(f'Строка {reader.line_num} должна содержать четыре поля.')
            stamp, visitor, variant, value = (part.strip() for part in row)
            try:
                observed = date.fromisoformat(stamp)
            except ValueError as exc:
                raise ValueError(f'Некорректная дата в строке {reader.line_num}.') from exc
            if not first <= observed <= min(last, datetime.now(UTC).date()):
                raise ValueError(f'Дата вне периода наблюдения в строке {reader.line_num}.')
            if not visitor or len(visitor) > 128 or visitor in seen:
                raise ValueError(f'Проверьте уникальность идентификатора в строке {reader.line_num}.')
            seen.add(visitor)
            if variant not in ('A', 'B'):
                raise ValueError(f'Ожидается группа A или B в строке {reader.line_num}.')
            if metric == 'fast':
                if not value.isascii() or not value.isdigit() or len(value) > 9 or int(value) == 0:
                    raise ValueError(f'Проверьте время загрузки в строке {reader.line_num}.')
                success = int(value) <= 2500
            else:
                if value not in ('0', '1'):
                    raise ValueError(f'Ожидается 0 или 1 в строке {reader.line_num}.')
                success = value == '1'
            group = counts[variant.lower()]
            group['visitors'] += 1
            group['events'] += int(success)
    except csv.Error as exc:
        raise ValueError('Проверьте формат CSV.') from exc
    if not all(group['visitors'] for group in counts.values()):
        raise ValueError('В файле нужны обе группы.')
    return counts
