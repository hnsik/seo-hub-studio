"""Prepare, confirm and reconcile a Vercel instant rollback."""
from datetime import UTC, datetime
import json
import re
from urllib.parse import quote
from uuid import uuid4

import publishing

DOMAIN = re.compile(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+\Z')
IN_PROGRESS = ('pending', 'in-progress')
RECONCILABLE = {'submitting', 'accepted', 'pending', 'unknown'}


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS vercel_rollbacks(
        id TEXT PRIMARY KEY, studio_id TEXT NOT NULL, stage TEXT NOT NULL, body TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS rollbacks_by_site ON vercel_rollbacks(studio_id)')


def load(db, ident):
    if not isinstance(ident, str) or not re.fullmatch(r'[a-f0-9]{32}', ident):
        raise ValueError('Выберите план отката.')
    row = db.execute('SELECT body FROM vercel_rollbacks WHERE id=?', (ident,)).fetchone()
    if row is None:
        raise KeyError('План отката не найден.')
    return json.loads(row['body'])


def store_state(db, operation, expected, **changes):
    updated = dict(operation, **changes)
    db.execute('UPDATE vercel_rollbacks SET stage=?,body=? WHERE id=? AND stage=?',
               (updated['stage'], json.dumps(updated, ensure_ascii=False), operation['id'], expected))
    return load(db, operation['id'])


def history(db, studio_id):
    return [json.loads(row['body']) for row in db.execute(
        """SELECT body FROM vercel_rollbacks WHERE studio_id=? AND stage!='planned'
           ORDER BY rowid DESC LIMIT 20""", (studio_id,))]


def project_job(operation, token):
    data = publishing.api_request('GET', '/v9/projects/' + operation['target'] + '?rollbackInfo=true',
                                  token, operation['team'])
    if data.get('id') != operation['target']:
        raise ValueError('Vercel вернул другой проект.')
    job = data.get('lastAliasRequest')
    return job if isinstance(job, dict) else {}


def current_alias(operation, token):
    alias = publishing.api_request('GET', '/v4/aliases/' + quote(operation['domain'], safe=''),
                                   token, operation['team'])
    ident = alias.get('deploymentId')
    if (alias.get('projectId') != operation['target'] or alias.get('alias') != operation['domain'] or alias.get('deletedAt')
        or not isinstance(ident, str) or not publishing.DEPLOY_ID.fullmatch(ident)):
        raise ValueError('Vercel не подтвердил активный деплой этого домена.')
    return ident


def request_time(job):
    value = job.get('requestedAt')
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str) and re.fullmatch(r'[1-9][0-9]{0,18}', value):
        return int(value)
    return 0


def preflight(operation, token):
    publishing.verify_domain(token, operation['team'], operation['target'], operation['domain'])
    version = publishing.api_request('GET', '/v13/deployments/' + operation['deployment'],
                                     token, operation['team'])
    if (version.get('id') != operation['deployment'] or version.get('projectId') != operation['target']
        or version.get('readyState') != 'READY' or version.get('target') != 'production'):
        raise ValueError('Vercel не подтвердил выбранный деплой Production.')
    job = project_job(operation, token)
    if job.get('jobStatus') in IN_PROGRESS:
        raise ValueError('В Vercel уже выполняется переключение Production.')
    active = current_alias(operation, token)
    if active == operation['deployment']:
        raise ValueError('Выбранный деплой уже обслуживает домен Production.')
    return active, request_time(job)


def prepare(store, raw):
    token = publishing.access_token(raw)
    studio_id, ident = raw.get('id'), raw.get('deployment')
    if not isinstance(studio_id, str) or not isinstance(ident, str) or not publishing.DEPLOY_ID.fullmatch(ident):
        raise ValueError('Выберите сохранённый деплой Production.')
    with store.connect() as db:
        saved = publishing.get_deployment(db, studio_id, ident)
    if saved['mode'] != 'production' or saved['status'] != 'READY' or not DOMAIN.fullmatch(saved['domain']):
        raise ValueError('Откат доступен для готового деплоя с подтверждённым доменом Production.')
    publishing.destination({'team': saved['team'], 'target': saved['target_project']}, include_project=True)
    operation = dict(id=uuid4().hex, studio_id=studio_id, deployment=ident, revision=saved['revision'],
                     domain=saved['domain'], target=saved['target_project'], team=saved['team'],
                     created=datetime.now(UTC).isoformat(), stage='planned')
    active, _ = preflight(operation, token)
    operation['previous'] = active
    with store.connect() as db:
        db.execute('INSERT INTO vercel_rollbacks VALUES (?,?,?,?)',
                   (operation['id'], studio_id, operation['stage'], json.dumps(operation, ensure_ascii=False)))
    return operation


def run(store, raw):
    token = publishing.access_token(raw)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        operation = load(db, raw.get('operation'))
        domain = raw.get('confirmation')
        if raw.get('confirmed') is not True or not isinstance(domain, str) or domain.strip().lower() != operation['domain']:
            raise ValueError('Подтвердите откат и введите домен Production.')
        if operation['stage'] != 'planned':
            return operation
        operation = store_state(db, operation, 'planned', stage='checking')
    try:
        active, baseline = preflight(operation, token)
        if active != operation['previous']:
            raise ValueError('Активный деплой изменился. Составьте новый план отката.')
    except ValueError as error:
        with store.connect() as db:
            return store_state(db, operation, 'checking', stage='blocked', message=str(error))
    with store.connect() as db:
        operation = store_state(db, operation, 'checking', stage='submitting', baseline=baseline)
    path = f'/v1/projects/{operation["target"]}/rollback/{operation["deployment"]}'
    try:
        publishing.api_request('POST', path, token, operation['team'], empty_ok=True)
    except publishing.Rejected as error:
        stage, message = 'rejected', str(error)
    except ValueError:
        stage, message = 'unknown', 'Ответ Vercel не подтверждён. Проверьте сохранённый статус.'
    else:
        stage, message = 'accepted', ''
    with store.connect() as db:
        return store_state(db, operation, 'submitting', stage=stage, message=message)


def status(store, raw):
    with store.connect() as db:
        operation = load(db, raw.get('operation'))
    original = operation['stage']
    if original not in RECONCILABLE:
        return operation
    token = publishing.access_token(raw)
    job = project_job(operation, token)
    active = current_alias(operation, token)
    stage = original
    message = operation.get('message', '')
    if (job.get('type') == 'rollback' and job.get('toDeploymentId') == operation['deployment']
        and job.get('fromDeploymentId') in (None, '', operation['previous'])
        and request_time(job) > operation['baseline']):
        remote = job.get('jobStatus')
        if remote in IN_PROGRESS or (remote == 'succeeded' and active != operation['deployment']):
            stage, message = 'pending', ''
        elif remote in ('succeeded', 'failed', 'skipped'):
            stage, message = remote, ''
    with store.connect() as db:
        return store_state(db, operation, original, stage=stage, active=active, message=message)
