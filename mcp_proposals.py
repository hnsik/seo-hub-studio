"""Review queue for MCP changes. Only the local editor may apply changes."""
from datetime import UTC, datetime
import json
from uuid import uuid4

from ai_content import LIMITS, target
from storage import Conflict

def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS mcp_proposals(
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL, status TEXT NOT NULL,
        created TEXT NOT NULL, body TEXT NOT NULL
    )''')

def deserialize(row):
    return dict(id=row['id'], project=row['project_id'], status=row['status'],
                created=row['created'], **json.loads(row['body']))

def list_proposals(db, project_id):
    return [deserialize(row) for row in db.execute(
        "SELECT * FROM mcp_proposals WHERE project_id=? ORDER BY (status='pending') DESC, created DESC LIMIT 100", (project_id,))]

def propose(store, project_id, revision, field, candidate, block=None):
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT body,revision FROM projects WHERE id=?', (project_id,)).fetchone()
        if not row:
            raise KeyError('Проект не найден.')
        if revision != row['revision']:
            raise Conflict('Версия проекта изменилась. Прочитайте актуальные данные.')
        project = json.loads(row['body'])
        container, key = target(project, field, block)
        if not isinstance(candidate, str) or len(candidate) > LIMITS[field]:
            raise ValueError('Предложенный текст превышает лимит поля.')
        if container[key] == candidate:
            raise ValueError('Предложение совпадает с текущим текстом.')
        payload = dict(field=field, block=block if field not in {'title', 'description'} else None,
                       revision=revision, original=container[key], candidate=candidate)
        body = json.dumps(payload, ensure_ascii=False)
        existing = db.execute('''SELECT * FROM mcp_proposals
                                 WHERE project_id=? AND status='pending' AND body=?''', (project_id, body)).fetchone()
        if existing:
            return deserialize(existing)
        if db.execute("SELECT count(*) FROM mcp_proposals WHERE project_id=? AND status='pending'",
                      (project_id,)).fetchone()[0] >= 30:
            raise ValueError('В очереди уже 30 предложений. Разберите их в редакторе.')
        ident = uuid4().hex
        created = datetime.now(UTC).isoformat()
        db.execute('INSERT INTO mcp_proposals VALUES(?,?,?,?,?)', (ident, project_id, 'pending', created, body))
        return dict(payload, id=ident, project=project_id, status='pending', created=created)

def review(store, project_id, ident, decision, revision):
    if decision not in ('apply', 'reject'):
        raise ValueError('Неизвестное действие.')
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM mcp_proposals WHERE project_id=? AND id=?', (project_id, ident)).fetchone()
        if not row:
            raise KeyError('Предложение не найдено.')
        if row['status'] != 'pending':
            raise Conflict('Предложение уже рассмотрено.')
        proposal = deserialize(row)
        saved = None
        if decision == 'apply':
            entry = db.execute('SELECT body,revision FROM projects WHERE id=?', (project_id,)).fetchone()
            if not entry:
                raise KeyError('Проект не найден.')
            if type(revision) is not int or revision != entry['revision']:
                raise Conflict('В редакторе открыта устаревшая версия проекта.')
            project = json.loads(entry['body'])
            container, key = target(project, proposal['field'], proposal['block'])
            if container[key] != proposal['original']:
                raise Conflict('Поле уже изменилось. Отклоните предложение или попросите обновить его.')
            container[key] = proposal['candidate']
            saved = store.save_in_transaction(db, project_id, project, revision, 'mcp_applied')
        status = 'applied' if decision == 'apply' else 'rejected'
        db.execute('UPDATE mcp_proposals SET status=? WHERE id=?', (status, ident))
        return dict(proposal=dict(proposal, status=status), project=saved)
