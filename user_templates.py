"""Reusable snapshots of local projects."""
import json
from uuid import uuid4

from storage import clean

def create_tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS user_templates(id TEXT PRIMARY KEY, name TEXT NOT NULL, body TEXT NOT NULL)')

def listing(db):
    return [dict(row) for row in db.execute('SELECT id,name FROM user_templates ORDER BY name,id')]

def save(db, project, name):
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValueError('Укажите название шаблона длиной до 120 символов.')
    result = dict(id=uuid4().hex, name=name.strip())
    snapshot = clean(dict(project, base=''))
    db.execute('INSERT INTO user_templates VALUES (?,?,?)', (result['id'], result['name'], json.dumps(snapshot, ensure_ascii=False)))
    return result

def read(db, ident, name):
    if not isinstance(ident, str) or not isinstance(name, str) or not name.strip() or len(name) > 140:
        raise ValueError('Выберите шаблон и укажите название проекта.')
    row = db.execute('SELECT body FROM user_templates WHERE id=?', (ident,)).fetchone()
    if row is None:
        raise KeyError('Шаблон не найден.')
    return dict(json.loads(row['body']), name=name.strip())
