"""Confirm and reconcile Cloudflare Pages Production changes."""
from datetime import UTC, datetime
import json
import re
from time import time
from uuid import uuid4

import cloudflare_pages as pages
from cloudflare_api import Rejected
import deployment_checks
import deployment_manifest
from storage import Conflict

DOMAIN = re.compile(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z')
BUSY = ('checking', 'sending')
RECONCILABLE = ('sending', 'unknown', 'accepted')
PLAN_TTL = 1800
SEND_TTL = 300


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS cf_production_operations(
        id TEXT PRIMARY KEY, studio_id TEXT NOT NULL, account TEXT NOT NULL, project TEXT NOT NULL,
        stage TEXT NOT NULL, body TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS cf_operations_by_site ON cf_production_operations(studio_id)')
    db.execute('CREATE INDEX IF NOT EXISTS cf_operations_by_target ON cf_production_operations(account,project,stage)')


def visible(operation):
    result = {key: value for key, value in operation.items() if key not in {'pages', 'fingerprint', 'started', 'expires'}}
    if operation['stage'] == 'planned' and operation['expires'] <= time():
        result.update(stage='expired', message='Срок плана истёк. Подготовьте новый план.')
    return result


def history(db, studio):
    return [visible(json.loads(row['body'])) for row in db.execute(
        '''SELECT body FROM cf_production_operations WHERE studio_id=?
           ORDER BY (stage IN ('sending','unknown','accepted')) DESC,rowid DESC LIMIT 25''', (studio,))]


def get(db, raw):
    studio, ident = raw.get('id'), raw.get('operation')
    if not isinstance(studio, str) or not isinstance(ident, str) or not re.fullmatch(r'[a-f0-9]{32}', ident):
        raise ValueError('Выберите сохранённый план Cloudflare Pages.')
    row = db.execute('SELECT body FROM cf_production_operations WHERE studio_id=? AND id=?', (studio, ident)).fetchone()
    if not row:
        raise KeyError('План Cloudflare Pages не найден в проекте.')
    return json.loads(row['body'])


def update(db, operation, **values):
    result = dict(operation, **values)
    db.execute('UPDATE cf_production_operations SET stage=?,body=? WHERE id=?',
               (result['stage'], json.dumps(result, ensure_ascii=False), result['id']))
    return result


def path(operation):
    return f'/accounts/{operation["account"]}/pages/projects/{operation["project"]}/deployments'


def project_state(operation, token, *, changing=False):
    remote = pages.target_project(operation['account'], operation['project'], token)
    if changing and remote.get('production_deployments_enabled') is False:
        raise Conflict('Cloudflare отключил деплои Production для проекта.')
    domain = operation['domain']
    subdomain = remote.get('subdomain')
    domains = remote.get('domains')
    if domain != subdomain:
        if not isinstance(domains, list) or domain not in domains:
            raise ValueError('Cloudflare не подтвердил домен существующего проекта.')
        route = f'/accounts/{operation["account"]}/pages/projects/{operation["project"]}/domains/{domain}'
        details = pages.api('GET', route, token)
        if not isinstance(details, dict) or details.get('name') != domain or details.get('status') != 'active':
            raise ValueError('Собственный домен ещё не активирован в Cloudflare Pages.')
    branch = remote.get('production_branch')
    if (not isinstance(branch, str) or not 1 <= len(branch) <= 255 or branch != branch.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in branch)):
        raise ValueError('Cloudflare не подтвердил ветку Production.')
    active = remote.get('canonical_deployment')
    active_id = ''
    if active is not None:
        canonical = pages.summarize(active, mode='production')
        if canonical['status'] != 'SUCCESS':
            raise ValueError('Cloudflare ещё не подтвердил готовый активный деплой.')
        active_id = canonical['id']
    latest = remote.get('latest_deployment')
    if changing and isinstance(latest, dict) and latest.get('environment') == 'production':
        if pages.summarize(latest, mode='production')['status'] not in pages.DONE:
            raise Conflict('В Cloudflare уже выполняется сборка Production.')
    return branch, active_id


def check_target(operation, token):
    branch, active = project_state(operation, token, changing=True)
    if branch != operation['branch'] or active != operation['previous']:
        raise Conflict('Ветка или активный деплой Cloudflare изменились. Подготовьте новый план.')
    if operation['kind'] == 'rollback':
        check_rollback(operation, token)


def check_rollback(operation, token):
    selected = operation['deployment']
    remote = pages.api('GET', path(operation) + '/' + selected, token)
    if pages.summarize(remote, selected, mode='production')['status'] != 'SUCCESS':
        raise ValueError('Cloudflare не подтвердил готовность деплоя для отката.')


def prepare(store, raw):
    token = pages.token_from(raw)
    project = store.get(raw.get('id'))
    saved_id = raw.get('deployment')
    restore_from = raw.get('restore_from')
    operation = dict(id=uuid4().hex, studio_id=project['id'], revision=project['revision'], stage='planned',
                     kind='publish', created=datetime.now(UTC).isoformat(), expires=time() + PLAN_TTL,
                     message='', deployment='')
    if restore_from is not None:
        with store.connect() as db:
            source = get(db, dict(raw, operation=restore_from))
        if source['kind'] != 'publish' or source['stage'] != 'active' or not source['previous']:
            raise Conflict('У этой операции отсутствует подтверждённый предыдущий деплой.')
        operation.update(kind='rollback', deployment=source['previous'], revision=None,
                         account=source['account'], project=source['project'], domain=source['domain'])
    elif saved_id is None:
        if type(raw.get('revision')) is not int or raw['revision'] != project['revision']:
            raise Conflict('Откройте актуальную ревизию сайта.')
        account, target = pages.destination(raw)
        domain = raw.get('domain')
        if not isinstance(domain, str) or len(domain) > 253 or not DOMAIN.fullmatch(domain):
            raise ValueError('Введите домен Production без https:// и пути.')
        operation.update(account=account.lower(), project=target, domain=domain,
                         check_after_publish=raw.get('check_after_publish') is True)
    else:
        if not isinstance(saved_id, str) or not pages.DEPLOYMENT.fullmatch(saved_id):
            raise ValueError('Выберите сохранённый деплой Production.')
        with store.connect() as db:
            saved = pages.get(db, project['id'], saved_id)
        if saved['mode'] != 'production' or saved['status'] != 'SUCCESS':
            raise ValueError('Откат доступен для готового Cloudflare Pages Production.')
        operation.update(kind='rollback', deployment=saved_id,
                         account=saved['account'], project=saved['project'], domain=saved['domain'],
                         revision=saved['revision'])
    operation['branch'], operation['previous'] = project_state(operation, token, changing=True)
    if operation['kind'] == 'rollback':
        if operation['previous'] == operation['deployment']:
            raise Conflict('Выбранный деплой уже активен в Production.')
        if restore_from is not None and operation['previous'] != source['deployment']:
            raise Conflict('После этой публикации активный деплой изменился.')
        check_rollback(operation, token)
    else:
        files, operation['fingerprint'] = pages.bundle(project, store.assets, domain=operation['domain'])
        operation.update(file_count=len(files), pages=deployment_manifest.pages(project, markers=True))
    with store.connect() as db:
        db.execute('INSERT INTO cf_production_operations VALUES (?,?,?,?,?,?)',
                   (operation['id'], project['id'], operation['account'], operation['project'], operation['stage'],
                    json.dumps(operation, ensure_ascii=False)))
    return visible(operation)


def assert_revision(db, operation):
    if operation['kind'] == 'publish':
        row = db.execute('SELECT revision FROM projects WHERE id=?', (operation['studio_id'],)).fetchone()
        if row is None or row['revision'] != operation['revision']:
            raise Conflict('Ревизия проекта изменилась. Подготовьте новый план.')


def claim(store, raw):
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        operation = get(db, raw)
        if raw.get('confirm') != operation['domain']:
            raise ValueError('Введите домен Production для подтверждения.')
        if operation['stage'] != 'planned':
            return operation, False
        if operation['expires'] <= time():
            raise Conflict('Срок плана истёк. Подготовьте новый план.')
        assert_revision(db, operation)
        for row in db.execute('''SELECT body FROM cf_production_operations
            WHERE account=? AND project=? AND stage IN ('checking','sending','unknown','accepted')''',
                              (operation['account'], operation['project'])).fetchall():
            other = json.loads(row['body'])
            if other['stage'] in BUSY and other['started'] + SEND_TTL <= time():
                stage = 'unknown' if other['stage'] == 'sending' else 'failed'
                update(db, other, stage=stage, message='Предыдущая операция прервана.')
                if stage == 'failed':
                    continue
            # Keep the same target locked until an ambiguous operation is reconciled.
            raise Conflict('Сначала проверьте результат предыдущей операции Production в истории её проекта.')
        return update(db, operation, stage='checking', started=time()), True


def accepted(db, operation, result):
    if operation['kind'] == 'publish':
        result = dict(result, mode='production', account=operation['account'], project=operation['project'],
                      branch=operation['branch'], domain=operation['domain'])
        saved = pages.record(db, {'id': operation['studio_id'], 'revision': operation['revision']}, result,
                             pages=operation['pages'])
        if operation['check_after_publish']:
            deployment_checks.schedule(db, 'cloudflare', saved)
    return update(db, operation, stage='accepted', deployment=result['id'], message='')


def apply(store, raw):
    token = pages.token_from(raw)
    operation, claimed = claim(store, raw)
    if not claimed:
        return visible(operation)
    sending = False

    def before_submit():
        nonlocal sending
        check_target(operation, token)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = get(db, raw)
            if current['stage'] != 'checking' or operation['started'] + SEND_TTL <= time():
                raise Conflict('Время проверки истекло. Подготовьте новый план.')
            assert_revision(db, operation)
            update(db, operation, stage='sending')
        sending = True

    try:
        if operation['kind'] == 'publish':
            project = store.get(operation['studio_id'])
            files, fingerprint = pages.bundle(project, store.assets, domain=operation['domain'])
            if project['revision'] != operation['revision'] or fingerprint != operation['fingerprint']:
                raise Conflict('Файлы проекта изменились. Подготовьте новый план.')
            check_target(operation, token)
            result = pages.send(operation['account'], operation['project'], operation['branch'], token, files,
                                before_submit=before_submit, operation=message(operation))
        else:
            before_submit()
            ident = operation['deployment']
            result = pages.summarize(pages.api('POST', path(operation) + '/' + ident + '/rollback', token),
                                     ident, mode='production')
    except (Conflict, ValueError, OSError, KeyError) as error:
        stage = 'unknown' if sending and not isinstance(error, Rejected) else 'failed'
        detail = ('Ответ Cloudflare не подтверждён. Сверьте операцию в истории.' if stage == 'unknown' else
                  str(error) if isinstance(error, (ValueError, Conflict, Rejected)) else 'Не удалось собрать файлы сайта.')
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = get(db, raw)
            if current['stage'] == ('sending' if sending else 'checking'):
                current = update(db, current, stage=stage, message=detail)
            return visible(current)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current = get(db, raw)
        return visible(accepted(db, current, result) if current['stage'] in ('sending', 'unknown') else current)


def message(operation):
    return 'SEO Hub Studio ' + operation['id']


def matching_deployment(operation, token):
    entries = pages.api('GET', path(operation) + '?env=production', token)
    if not isinstance(entries, list):
        raise ValueError('Cloudflare не вернул список деплоев Production.')
    for entry in entries:
        trigger = entry.get('deployment_trigger') if isinstance(entry, dict) else None
        metadata = trigger.get('metadata') if isinstance(trigger, dict) else None
        if isinstance(metadata, dict) and metadata.get('commit_message') == message(operation):
            return pages.summarize(entry, mode='production', project=operation['project'])
    return None


def reconcile(store, raw):
    token = pages.token_from(raw)
    with store.connect() as db:
        operation = get(db, raw)
    if operation['stage'] not in RECONCILABLE:
        return visible(operation)
    if operation['stage'] == 'sending' and operation['started'] + SEND_TTL > time():
        return visible(operation)
    _, active = project_state(operation, token)
    result = None
    if operation['kind'] == 'publish':
        ident = operation['deployment']
        result = (pages.summarize(pages.api('GET', path(operation) + '/' + ident, token), ident,
                                  mode='production', project=operation['project']) if ident else
                  matching_deployment(operation, token))
    selected = operation['deployment'] or (result['id'] if result else '')
    stage, detail = 'unknown', 'Cloudflare пока не подтвердил выбранную операцию.'
    if selected and active == selected:
        stage, detail = 'active', 'Версия активна в Cloudflare Pages Production.'
    elif result and result['status'] in (pages.DONE - {'SUCCESS'}):
        stage, detail = 'failed', 'Сборка Production завершилась без публикации.'
    elif selected and active != operation['previous']:
        stage, detail = 'superseded', 'В Production активен другой деплой.'
    elif operation['stage'] == 'accepted' or result:
        stage, detail = 'accepted', 'Cloudflare принял операцию. Активный деплой пока не изменился.'
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current = get(db, raw)
        if current != operation:
            return visible(current)
        if result and not operation['deployment']:
            current = accepted(db, operation, result)
        if result:
            saved = pages.update(db, pages.get(db, current['studio_id'], result['id']), result)
            deployment_checks.activate(db, 'cloudflare', saved)
        return visible(update(db, current, stage=stage, message=detail))
