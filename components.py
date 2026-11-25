"""Reusable user components backed by the same validator as project blocks."""
import json
from uuid import uuid4

from presets import project
from storage import clean

def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS components(
        id TEXT PRIMARY KEY, name TEXT NOT NULL, body TEXT NOT NULL
    )''')

def listing(db):
    return [dict(row) for row in db.execute('SELECT id,name FROM components ORDER BY name,id')]

def save(db, site, raw):
    from render import page_data

    name, slug = raw.get('name'), raw.get('page', '')
    if not isinstance(name, str) or not name.strip() or len(name) > 120 or not isinstance(slug, str):
        raise ValueError('Укажите название компонента.')
    block = next((item for item in page_data(site, slug)['blocks'] if item['id'] == raw.get('block')), None)
    if block is None:
        raise KeyError('Блок не найден.')
    content = {key: value for key, value in block.items() if key != 'containers'}
    ident = uuid4().hex
    db.execute('INSERT INTO components VALUES (?,?,?)', (ident, name.strip(), json.dumps(content)))
    return dict(id=ident, name=name.strip())

def instantiate(db, ident):
    if not isinstance(ident, str):
        raise ValueError('Некорректный компонент.')
    row = db.execute('SELECT body FROM components WHERE id=?', (ident,)).fetchone()
    if row is None:
        raise KeyError('Компонент не найден.')
    block = dict(json.loads(row['body']), id=uuid4().hex)
    return clean(project('Component', '', '#000000', '#ffffff', [block]))['blocks'][0]
