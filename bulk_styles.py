"""Preview and atomically apply styles to explicitly selected projects."""
from datetime import UTC, datetime
import re
from uuid import uuid4

from backup import LIMIT, make_backup
from render import HEX
from storage import Conflict

FIELDS = ('background', 'accent', 'motion')
MAX_PROJECTS = 10


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS style_backups(
        id TEXT PRIMARY KEY, project TEXT NOT NULL, revision INTEGER NOT NULL,
        occurred TEXT NOT NULL, body BLOB NOT NULL
    )''')


def selected_projects(store, selected):
    if not isinstance(selected, list) or not 1 <= len(selected) <= MAX_PROJECTS:
        raise ValueError('Выберите от 1 до 10 проектов.')
    projects = {}
    for entry in selected:
        if not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or type(entry.get('revision')) is not int:
            raise ValueError('Некорректная запись проекта.')
        project = store.get(entry['id'])
        if project['id'] in projects:
            raise ValueError('Проект выбран несколько раз.')
        if project['revision'] != entry['revision']:
            raise Conflict(f'Проект «{project["name"]}» изменился. Откройте новую версию списка.')
        projects[project['id']] = project
    return projects


def selection(store, options):
    changes = options.get('styles')
    if not isinstance(changes, dict) or not changes or set(changes) - set(FIELDS):
        raise ValueError('Отметьте свойства оформления для изменения.')
    for key, value in changes.items():
        if key == 'motion':
            if type(value) is not bool:
                raise ValueError('Укажите режим анимации.')
        elif not isinstance(value, str) or not HEX.fullmatch(value):
            raise ValueError('Введите цвет в формате #RRGGBB.')
    planned = []
    for project in selected_projects(store, options.get('projects')).values():
        differences = {key: {'before': project[key], 'after': changes[key]}
                       for key in FIELDS if key in changes and project[key] != changes[key]}
        if differences:
            planned.append((project, differences))
    return planned


def preview(store, options):
    return [{'id': project['id'], 'name': project['name'], 'changes': differences}
            for project, differences in selection(store, options)]


def apply(store, options):
    return commit(store, [
        (project, dict(project, **{key: value['after'] for key, value in differences.items()}))
        for project, differences in selection(store, options)
    ], 'styles_changed')


def commit(store, projects, action):
    staged = []
    total_bytes = 0
    for project, updated in projects:
        backup = make_backup(project, store.assets)
        total_bytes += len(backup)
        if total_bytes > LIMIT:
            raise ValueError('Резервные копии превышают 45 МиБ. Выберите меньше проектов.')
        staged.append((project, updated, backup))
    records = []
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for project, updated, backup in staged:
            version = project['revision']
            ident = uuid4().hex
            db.execute('INSERT INTO style_backups VALUES (?,?,?,?,?)',
                       (ident, project['id'], version, datetime.now(UTC).isoformat(), backup))
            store.save_in_transaction(db, project['id'], updated, version, action)
            records.append(dict(id=ident, name=project['name'], revision=version))
    return records


def backups(db, offset):
    if type(offset) is not int or not 0 <= offset <= 1_000_000:
        raise ValueError('Некорректная страница.')
    total = db.execute('SELECT count(*) FROM style_backups').fetchone()[0]
    rows = db.execute('''SELECT b.id,b.revision,b.occurred,p.name FROM style_backups AS b
                         JOIN projects AS p ON b.project=p.id
                         ORDER BY b.occurred DESC,b.id LIMIT 20 OFFSET ?''', (offset,))
    return dict(total=total, backups=[dict(row) for row in rows])


def read_backup(db, ident):
    if not re.fullmatch(r'[a-f0-9]{32}', ident):
        raise ValueError('Выберите резервную копию.')
    row = db.execute('SELECT body FROM style_backups WHERE id=?', (ident,)).fetchone()
    if row is None:
        raise KeyError('Резервная копия не найдена.')
    return row['body']
