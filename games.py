"""Local, sourced game records for project drafts and optional AI context."""
import csv
from datetime import UTC, date, datetime
from decimal import Decimal
from io import StringIO
import json
import re
import unicodedata
from uuid import uuid4

from presets import block, presets, project
from render import external
from storage import Conflict

LIMIT = 512_000
FIELDS = {
    'name': 140, 'aliases': 350, 'developer': 160, 'category': 100,
    'description': 1600, 'mechanics': 1600, 'rules': 1600, 'source': 500,
    'verified_on': 10, 'rtp': 16, 'multiplier': 20, 'demo': 500,
    'languages': 300, 'geo': 350, 'media': 500, 'notes': 1200, 'released_on': 10,
}
FLAGS = ('watched', 'favorite')

def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS games(
        id TEXT PRIMARY KEY, identity TEXT NOT NULL UNIQUE,
        revision INTEGER NOT NULL, updated TEXT NOT NULL, body TEXT NOT NULL
    )''')

def identity(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())

def validate(raw):
    game = {}
    for key, limit in FIELDS.items():
        value = raw.get(key, '')
        if not isinstance(value, str) or len(value) > limit:
            raise ValueError(f'Недопустимое значение поля {key}.')
        game[key] = value.strip()
    if not game['name']:
        raise ValueError('Укажите название игры.')
    for key in ('source', 'demo', 'media'):
        if game[key] and not external(game[key]):
            raise ValueError(f'В поле {key} требуется ссылка HTTP(S).')
    for key in ('verified_on', 'released_on'):
        value = game[key]
        if value and (not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value) or not game['source']):
            raise ValueError('Для даты проверки или выпуска укажите дату YYYY-MM-DD и источник сведений.')
        if value and date.fromisoformat(value) > datetime.now(UTC).date():
            raise ValueError('Дата проверки или выпуска находится в будущем.')
    if game['released_on'] and not game['verified_on']:
        raise ValueError('Укажите дату сверки подтверждённого выпуска.')
    if game['released_on'] > game['verified_on']:
        raise ValueError('Дата выпуска должна предшествовать дате сверки или совпадать с ней.')
    for key, ceiling in [('rtp', 100), ('multiplier', 1_000_000_000_000)]:
        value = game[key].replace(',', '.')
        if not value:
            continue
        if not game['source'] or not game['verified_on']:
            raise ValueError('Для числовых характеристик укажите источник и дату проверки.')
        if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', value) or not 0 < Decimal(value) <= ceiling:
            raise ValueError(f'Недопустимая числовая характеристика: {key}.')
        game[key] = value
    return game

def unpack(row):
    game = {'released_on': '', 'watched': False, 'favorite': False}
    game.update(json.loads(row['body']))
    return dict(id=row['id'], revision=row['revision'], updated=row['updated'], **game)

def lookup(db, ident):
    if not isinstance(ident, str):
        raise ValueError('Неверный идентификатор игры.')
    row = db.execute('SELECT * FROM games WHERE id=?', (ident,)).fetchone()
    if row is None:
        raise KeyError('Игра не найдена.')
    return unpack(row)

def listing(db, query='', offset=0, *, developer='', category='', scope=''):
    if max(len(query), len(developer), len(category)) > 240 or not 0 <= offset <= 100_000:
        raise ValueError('Некорректный поиск.')
    if scope and scope not in FLAGS:
        raise ValueError('Выберите список наблюдения или избранное.')
    needle = identity(query)
    developer, category = identity(developer), identity(category)
    found = []
    for row in db.execute('SELECT * FROM games ORDER BY updated DESC, id'):
        game = unpack(row)
        if (needle in identity(' '.join(game[field] for field in ('name', 'aliases', 'developer', 'category')))
                and developer in identity(game['developer']) and category in identity(game['category'])
                and (not scope or game[scope])):
            found.append(game)
    return dict(total=len(found), items=found[offset:offset + 40])

def save(db, raw):
    game = validate(raw)
    existing = raw.get('id')
    current = lookup(db, existing) if existing is not None else None
    for flag in FLAGS:
        value = raw.get(flag, current[flag] if current else False)
        if type(value) is not bool:
            raise ValueError('Некорректная отметка карточки.')
        game[flag] = value
    key = identity(game['name'])
    occupied = db.execute('SELECT id FROM games WHERE identity=?', (key,)).fetchone()
    if occupied and occupied['id'] != existing:
        raise Conflict('Запись с таким названием уже есть.')
    now = datetime.now(UTC).isoformat()
    payload = json.dumps(game, ensure_ascii=False)
    if current:
        if type(raw.get('revision')) is not int or raw['revision'] != current['revision']:
            raise Conflict('Карточка изменилась. Откройте её заново.')
        db.execute('UPDATE games SET identity=?,body=?,updated=?,revision=revision+1 WHERE id=?',
                   (key, payload, now, existing))
        return lookup(db, existing)
    ident = uuid4().hex
    db.execute('INSERT INTO games VALUES (?,?,1,?,?)', (ident, key, now, payload))
    return lookup(db, ident)

def import_csv(db, raw):
    try:
        text = raw.decode('utf-8-sig')
        table = csv.DictReader(StringIO(text), strict=True)
        if not table.fieldnames or 'name' not in table.fieldnames or len(set(table.fieldnames)) != len(table.fieldnames):
            raise ValueError('CSV должен содержать уникальные колонки и поле name.')
        imported, skipped = 0, 0
        for index, row in enumerate(table):
            if index >= 500:
                raise ValueError('Импорт ограничен 500 строками.')
            try:
                game = validate(row)
            except ValueError as exc:
                raise ValueError(f'Строка {table.line_num}: {exc}') from exc
            if db.execute('SELECT 1 FROM games WHERE identity=?', (identity(game['name']),)).fetchone():
                skipped += 1
                continue
            save(db, game)
            imported += 1
        return dict(imported=imported, skipped=skipped)
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError('Ожидается корректный CSV в UTF-8 с разделителем-запятой.') from exc

def export_csv(db):
    output = StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(FIELDS)
    for row in db.execute('SELECT body FROM games ORDER BY identity'):
        game = json.loads(row['body'])
        writer.writerow([("'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value)
                         for value in (game.get(key, '') for key in FIELDS)])
    return output.getvalue().encode('utf-8-sig')

def facts(game):
    values = [('Разработчик', game['developer']), ('Категория', game['category']), ('Языки', game['languages']),
              ('Дата выпуска', game.get('released_on', '')), ('Дата сверки', game['verified_on'])]
    if game['source'] and game['verified_on']:
        values.extend([('RTP', game['rtp'] + '%' if game['rtp'] else ''),
                       ('Максимальный множитель', '×' + game['multiplier'] if game['multiplier'] else '')])
    return [(label, value) for label, value in values if value]

def make_project(game, template):
    if type(template) is not int or not 0 <= template < 11:
        raise ValueError('Выберите шаблон проекта.')
    design = presets()[template]
    name = game['name']
    evidence = '\n'.join(label + '|' + ' '.join(value.replace('|', ' ').split()) for label, value in facts(game))
    blocks = [block('header', name), block('hero', name, game['description'], button='Правила', url='#about')]
    if game['mechanics'] or game['rules']:
        blocks.append(block('text', 'Об игре', '\n\n'.join(filter(None, (game['mechanics'], game['rules'])))))
    else:
        blocks[1].update(button='', url='')
    if evidence:
        blocks.append(block('facts', 'Характеристики', evidence))
    if game['geo']:
        blocks.append(block('notice', 'Географические ограничения', game['geo']))
    links = '\n'.join(label + '|' + url for label, url in [('Официальный источник', game['source']),
                                                         ('Демо', game['demo'])] if url)
    if links:
        blocks.append(block('links', 'Источники', links))
    blocks.append(block('footer', name))
    return project(name, game['description'][:700], design['background'], design['accent'], blocks)

def ai_context(game):
    return json.dumps({
        'name': game['name'], 'description': game['description'], 'mechanics': game['mechanics'],
        'rules': game['rules'], 'restricted_geos': game['geo'], 'facts': dict(facts(game)),
        'source': game['source'],
    }, ensure_ascii=False)
