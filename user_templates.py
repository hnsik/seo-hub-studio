"""Reusable snapshots of local projects."""
from io import BytesIO
import json
from uuid import uuid4
from zipfile import BadZipFile, ZipFile, ZIP_STORED

from backup import LIMIT, make_backup, read_backup, write_asset
from storage import clean

LIBRARY_SIZE = 30
MANIFEST_LIMIT = 256 * 1024
FIELDS = 'id,name,category,tags,favorite'


def create_tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS user_templates(id TEXT PRIMARY KEY, name TEXT NOT NULL, body TEXT NOT NULL)')
    columns = {row[1] for row in db.execute('PRAGMA table_info(user_templates)')}
    for name, definition in (
        ('category', "TEXT NOT NULL DEFAULT ''"),
        ('tags', "TEXT NOT NULL DEFAULT '[]'"),
        ('favorite', 'INTEGER NOT NULL DEFAULT 0'),
    ):
        if name not in columns:
            db.execute(f'ALTER TABLE user_templates ADD COLUMN {name} {definition}')


def description(row):
    return dict(id=row['id'], name=row['name'], category=row['category'],
                tags=json.loads(row['tags']), favorite=bool(row['favorite']))


def listing(db):
    return [description(row) for row in db.execute(
        f'SELECT {FIELDS} FROM user_templates ORDER BY favorite DESC,name,id')]


def metadata(name, options):
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValueError('Укажите название шаблона длиной до 120 символов.')
    category = options.get('category', '')
    tags = options.get('tags', [])
    favorite = options.get('favorite', False)
    if not isinstance(category, str) or len(category) > 60 or not isinstance(tags, list) or len(tags) > 12:
        raise ValueError('Введите категорию до 60 символов и до 12 тегов.')
    normalized = {}
    for tag in tags:
        if not isinstance(tag, str) or not tag.strip() or len(tag.strip()) > 32:
            raise ValueError('Длина тега должна быть от 1 до 32 символов.')
        normalized.setdefault(tag.strip().casefold(), tag.strip())
    if type(favorite) is not bool:
        raise ValueError('Некорректный статус избранного.')
    return dict(name=name.strip(), category=category.strip(), tags=list(normalized.values()), favorite=favorite)


def insert(db, snapshot, info):
    ident = uuid4().hex
    db.execute('INSERT INTO user_templates (id,name,body,category,tags,favorite) VALUES (?,?,?,?,?,?)',
               (ident, info['name'], json.dumps(snapshot, ensure_ascii=False), info['category'],
                json.dumps(info['tags'], ensure_ascii=False), info['favorite']))
    return dict(id=ident, **info)


def save(db, project, name, options=None):
    return insert(db, clean(dict(project, base='')), metadata(name, options or {}))


def update(db, ident, options):
    info = metadata(options.get('name'), options)
    result = db.execute('UPDATE user_templates SET name=?,category=?,tags=?,favorite=? WHERE id=?',
                        (info['name'], info['category'], json.dumps(info['tags'], ensure_ascii=False),
                         info['favorite'], ident))
    if result.rowcount == 0:
        raise KeyError('Шаблон не найден.')
    return dict(id=ident, **info)


def snapshot(db, ident):
    row = db.execute('SELECT body FROM user_templates WHERE id=?', (ident,)).fetchone()
    if row is None:
        raise KeyError('Шаблон не найден.')
    return json.loads(row['body'])


def read(db, ident, name):
    if not isinstance(ident, str) or not isinstance(name, str) or not name.strip() or len(name) > 140:
        raise ValueError('Выберите шаблон и укажите название проекта.')
    return dict(snapshot(db, ident), name=name.strip())


def duplicate(db, ident, name):
    row = db.execute(f'SELECT {FIELDS},body FROM user_templates WHERE id=?', (ident,)).fetchone()
    if row is None:
        raise KeyError('Шаблон не найден.')
    return insert(db, json.loads(row['body']), metadata(name, description(row)))


def export_library(db, directory):
    rows = db.execute(f'SELECT {FIELDS},body FROM user_templates ORDER BY name,id LIMIT ?',
                      (LIBRARY_SIZE + 1,)).fetchall()
    if not 1 <= len(rows) <= LIBRARY_SIZE:
        raise ValueError('Архив библиотеки должен содержать от 1 до 30 шаблонов.')
    output = BytesIO()
    remaining = LIMIT
    with ZipFile(output, 'w', ZIP_STORED) as archive:
        items = [description(row) for row in rows]
        for item in items:
            item.pop('id')
        manifest = {'format': 1, 'templates': items}
        archive.writestr('library.json', json.dumps(manifest, ensure_ascii=False))
        for index, row in enumerate(rows):
            payload = make_backup(json.loads(row['body']), directory)
            _, _, size = read_backup(payload, remaining)
            remaining -= size
            archive.writestr(f'{index}.zip', payload)
    if output.tell() > LIMIT:
        raise ValueError('Архив библиотеки превышает 45 МиБ.')
    return output.getvalue()


def import_library(raw, store):
    snapshots = []
    media = {}
    remaining = LIMIT
    try:
        with ZipFile(BytesIO(raw)) as archive:
            entries = archive.infolist()
            names = {entry.filename for entry in entries}
            if len(entries) != len(names) or len(entries) > LIBRARY_SIZE + 1 or sum(e.file_size for e in entries) > LIMIT:
                raise ValueError('Превышен размер библиотеки или в ZIP есть повторяющиеся файлы.')
            if 'library.json' not in names or archive.getinfo('library.json').file_size > MANIFEST_LIMIT:
                raise ValueError('В ZIP отсутствует корректный library.json.')
            manifest = json.loads(archive.read('library.json'))
            if not isinstance(manifest, dict) or manifest.get('format') != 1:
                raise ValueError('Версия архива библиотеки не поддерживается.')
            items = manifest.get('templates')
            if not isinstance(items, list) or not 1 <= len(items) <= LIBRARY_SIZE:
                raise ValueError('Архив библиотеки должен содержать от 1 до 30 шаблонов.')
            if names != {'library.json', *(f'{index}.zip' for index in range(len(items)))}:
                raise ValueError('Состав архива не совпадает с описанием библиотеки.')
            for index, item in enumerate(items):
                if not isinstance(item, dict):
                    raise ValueError('Некорректное описание шаблона.')
                info = metadata(item.get('name'), item)
                project, assets, size = read_backup(archive.read(f'{index}.zip'), remaining)
                remaining -= size
                snapshots.append((dict(project, base=''), info))
                media.update(assets)
    except (BadZipFile, UnicodeDecodeError, RuntimeError, NotImplementedError) as exc:
        raise ValueError('Невозможно прочитать ZIP библиотеки.') from exc
    for name, payload in media.items():
        write_asset(store.assets, name, payload)
    with store.connect() as db:
        for project, info in snapshots:
            insert(db, project, info)
    return len(snapshots)
