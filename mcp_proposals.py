"""Review queue for MCP changes. Only the local editor may apply changes."""
from datetime import UTC, datetime
from hashlib import sha256
import json
from uuid import uuid4

from ai_content import target, LIMITS
from backup import make_backup
import mcp_actions as actions
from render import render, export
from storage import Conflict, clean


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS mcp_proposals(
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL, status TEXT NOT NULL,
        created TEXT NOT NULL, body TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS mcp_snapshots(
        proposal TEXT PRIMARY KEY, body TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS mcp_queue ON mcp_proposals(project_id,status,created)')


def deserialize(row):
    return dict(id=row['id'], project=row['project_id'], status=row['status'],
                created=row['created'], **json.loads(row['body']))


def list_proposals(db, project_id):
    return [deserialize(row) for row in db.execute(
        "SELECT * FROM mcp_proposals WHERE project_id=? ORDER BY (status='pending') DESC, created DESC LIMIT 100", (project_id,))]


def lookup(db, project_id, ident):
    row = db.execute('SELECT * FROM mcp_proposals WHERE project_id=? AND id=?', (project_id, ident)).fetchone()
    if not row:
        raise KeyError('Предложение не найдено.')
    return deserialize(row)


def current(db, project_id, revision):
    row = db.execute('SELECT body,revision FROM projects WHERE id=?', (project_id,)).fetchone()
    if not row:
        raise KeyError('Проект не найден.')
    if type(revision) is not int or revision != row['revision']:
        raise Conflict('Версия проекта изменилась. Прочитайте актуальные данные.')
    return json.loads(row['body'])


def enqueue(db, project_id, payload, snapshot=None):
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
    if snapshot is not None:
        db.execute('INSERT INTO mcp_snapshots VALUES(?,?)', (ident, json.dumps(snapshot, ensure_ascii=False)))
    return dict(payload, id=ident, project=project_id, status='pending', created=created)


def propose(store, project_id, revision, field, candidate, block=None):
    """Legacy single-field API, including proposals already present in old profiles."""
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        project = current(db, project_id, revision)
        container, key = target(project, field, block)
        if container is not project and container['kind'] in ('custom_html', 'code'):
            raise ValueError('Изменяйте пользовательский код только в локальном редакторе.')
        actions.text(candidate, LIMITS[field])
        if container[key] == candidate:
            raise ValueError('Предложение совпадает с текущим текстом.')
        payload = dict(field=field, block=block if field not in {'title', 'description'} else None,
                       revision=revision, original=container[key], candidate=candidate)
        return enqueue(db, project_id, payload)


def request(store, project_id, revision, operation, **args):
    with store.connect() as db:
        source = current(db, project_id, revision)
        doc, details = actions.prepare(db, project_id, source, operation, args)
    fingerprint = sha256(json.dumps(args, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    payload = dict(field=operation, operation=operation, revision=revision, block=args.get('block_id'),
                   fingerprint=fingerprint, **details)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current(db, project_id, revision)
        return enqueue(db, project_id, payload, doc)


def candidate(db, proposal, revision):
    if proposal['status'] != 'pending':
        raise Conflict('Предложение уже рассмотрено.')
    if proposal['revision'] != revision:
        raise Conflict('Предложение относится к прежней версии. Запросите новое.')
    project = current(db, proposal['project'], revision)
    if 'operation' in proposal:
        snapshot = db.execute('SELECT body FROM mcp_snapshots WHERE proposal=?', (proposal['id'],)).fetchone()
        if not snapshot:
            raise Conflict('Предложение больше недоступно.')
        return clean(json.loads(snapshot['body']))
    container, key = target(project, proposal['field'], proposal['block'])
    if container[key] != proposal['original']:
        raise Conflict('Поле уже изменилось. Отклоните предложение или попросите обновить его.')
    container[key] = proposal['candidate']
    return clean(project)


def preview(store, project_id, ident):
    with store.connect() as db:
        proposal = lookup(db, project_id, ident)
        doc = candidate(db, proposal, proposal['revision'])
    return render(doc, store.assets, preview=True, slug=proposal.get('slug', ''))[0]


def finish(db, proposal, status):
    if proposal['status'] != 'pending':
        raise Conflict('Предложение уже рассмотрено.')
    db.execute('UPDATE mcp_proposals SET status=? WHERE id=?', (status, proposal['id']))
    db.execute('DELETE FROM mcp_snapshots WHERE proposal=?', (proposal['id'],))
    return dict(proposal, status=status)


def review(store, project_id, ident, decision, revision, confirmed=False, destructive=False):
    if decision not in ('apply', 'reject'):
        raise ValueError('Неизвестное действие.')
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        proposal = lookup(db, project_id, ident)
        if decision == 'reject':
            return dict(proposal=finish(db, proposal, 'rejected'), project=None)
        operation = proposal.get('operation')
        if operation and confirmed is not True:
            raise ValueError('Подтвердите предложенное действие в редакторе.')
        if operation in actions.DESTRUCTIVE and destructive is not True:
            raise ValueError('Отдельно подтвердите удаление блока или восстановление версии.')
        if operation in actions.ARCHIVES:
            raise ValueError('Для этого запроса скачайте архив.')
        doc = candidate(db, proposal, revision)
        if operation in actions.NEW:
            new_id = store.insert(db, doc, 'mcp_created')
            saved = dict(doc, id=new_id, revision=1)
        elif operation in ('request_deployment', 'generate_content'):
            return dict(proposal=finish(db, proposal, 'forwarded'), project=None, provider=proposal.get('provider'))
        else:
            saved = store.save_in_transaction(db, project_id, doc, revision, 'mcp_applied')
        return dict(proposal=finish(db, proposal, 'applied'), project=saved)


def archive(store, data):
    if data.get('confirmed') is not True:
        raise ValueError('Подтвердите создание ZIP.')
    project_id, ident, revision = data.get('id'), data.get('proposal'), data.get('revision')
    with store.connect() as db:
        proposal = lookup(db, project_id, ident)
        op = proposal.get('operation')
        if op not in actions.ARCHIVES:
            raise ValueError('Ожидается запрос архива.')
        doc = candidate(db, proposal, revision)
    content = (make_backup if op == 'create_backup' else export)(doc, store.assets)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current(db, project_id, revision)
        finish(db, lookup(db, project_id, ident), 'prepared')
    return content


def task(store, project_id, ident, enabled, cancel=False):
    with store.connect() as db:
        if cancel:
            db.execute('BEGIN IMMEDIATE')
        proposal = lookup(db, project_id, ident)
        op = proposal.get('operation', 'propose_content_change')
        if cancel:
            if op not in enabled:
                raise ValueError('Роль не разрешает отменить эту задачу.')
            proposal = finish(db, proposal, 'cancelled')
        return dict(task_id=ident, operation=op, status=proposal['status'], revision=proposal['revision'])
