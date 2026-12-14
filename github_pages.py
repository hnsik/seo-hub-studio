"""Plan and publish a saved static revision to an existing GitHub Pages branch."""
from base64 import b64decode, b64encode
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from hashlib import sha1
import json
from pathlib import Path
import re
from urllib.parse import quote, urlsplit
from uuid import uuid4

import deployment_manifest
import editorial
import github_api as api
import site_migration
from domain_expiration import normalize_domain
from render import external, project_assets, asset_path, site_files
from site_center import audit_project
from storage import Conflict

MAX_BYTES = 12 * 1024 * 1024
FILE_LIMIT = 400
PLAN_TTL = timedelta(minutes=20)
SEND_TTL = timedelta(minutes=2)
IDENT = re.compile(r'[0-9a-f]{32}')
BRANCH = re.compile(r'[A-Za-z0-9._/-]{1,160}')


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS github_page_jobs(
        id TEXT PRIMARY KEY, studio_id TEXT NOT NULL, repository_id INTEGER NOT NULL,
        branch TEXT NOT NULL, folder TEXT NOT NULL, created TEXT NOT NULL,
        stage TEXT NOT NULL, commit_oid TEXT, build TEXT, body TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS pages_history_by_project ON github_page_jobs(studio_id,created DESC)')
    db.execute('''CREATE TABLE IF NOT EXISTS github_page_targets(
        repository_id INTEGER NOT NULL, branch TEXT NOT NULL, folder TEXT NOT NULL,
        studio_id TEXT NOT NULL, owned TEXT NOT NULL, commit_oid TEXT NOT NULL,
        PRIMARY KEY(repository_id,branch,folder)
    )''')


def object_result(value):
    if not isinstance(value, dict):
        raise ValueError('GitHub вернул неожиданный ответ.')
    return value


def branch_name(name):
    if (not isinstance(name, str) or not BRANCH.fullmatch(name)
            or name.startswith(('/', '-')) or name.endswith('.')
            or '..' in name or any(not segment or segment.startswith('.') or segment.endswith('.lock')
                                   for segment in name.split('/'))):
        raise ValueError('Источник Pages использует неподдерживаемое имя ветки.')
    return name


def pages_url(site, repository):
    value = site.get('html_url')
    if not isinstance(value, str) or len(value) > 480 or not external(value):
        raise ValueError('GitHub Pages не вернул публичный адрес.')
    parsed = urlsplit(value)
    host = normalize_domain(parsed.hostname)
    if parsed.scheme != 'https' or parsed.query or parsed.fragment or parsed.port not in (None, 443):
        raise ValueError('Публикация требует подтверждённого HTTPS-адреса GitHub Pages.')
    owner, name = repository.lower().split('/')
    path = parsed.path.rstrip('/')
    default_host = owner + '.github.io'
    if host == default_host:
        expected = '' if name == default_host else '/' + name
        if path.casefold() != expected:
            raise ValueError('GitHub вернул адрес другого сайта Pages.')
    elif not site.get('cname') or normalize_domain(site['cname']) != host or path:
        raise ValueError('GitHub Pages не подтвердил собственный домен.')
    return 'https://' + host + path + '/'


def inspect_target(repository, token):
    meta = object_result(api.request('/repos/' + repository, token))
    name, ident = api.repository(meta.get('full_name')), meta.get('id')
    if name.casefold() != repository.casefold() or type(ident) is not int or ident <= 0:
        raise ValueError('GitHub вернул другой репозиторий.')
    if meta.get('archived') or meta.get('disabled'):
        raise ValueError('Выберите доступный для записи репозиторий.')
    route = '/repos/' + name
    site = object_result(api.request(route + '/pages', token))
    source = site.get('source')
    if site.get('build_type') != 'legacy' or not isinstance(source, dict) or source.get('path') not in ('/', '/docs'):
        raise ValueError('Выберите существующий GitHub Pages со сборкой из ветки и источником / или /docs.')
    folder = source['path']
    branch = branch_name(source.get('branch'))
    url = pages_url(site, name)
    ref = object_result(api.request(route + '/git/ref/heads/' + quote(branch, safe='/'), token))
    ref_object = object_result(ref.get('object'))
    if ref.get('ref') != 'refs/heads/' + branch or ref_object.get('type') != 'commit':
        raise ValueError('GitHub вернул другую ветку.')
    return dict(repository=name, repository_id=ident, branch=branch, folder=folder,
                head=api.oid(ref_object.get('sha')), url=url)


def tree(target, token, commit=None):
    route = '/repos/' + target['repository']
    if commit is None:
        commit = object_result(api.request(route + '/git/commits/' + target['head'], token))
    if commit.get('sha') != target['head']:
        raise ValueError('GitHub вернул другой коммит.')
    tree_oid = api.oid(object_result(commit.get('tree')).get('sha'))
    data = object_result(api.request(route + '/git/trees/' + tree_oid + '?recursive=1', token))
    if data.get('sha') != tree_oid or data.get('truncated') is not False or not isinstance(data.get('tree'), list):
        raise ValueError('GitHub не вернул полное дерево файлов публикации.')
    paths = {}
    for entry in data['tree']:
        path = object_result(entry).get('path')
        if not isinstance(path, str) or path in paths or any(not part or part in ('.', '..') for part in path.split('/')):
            raise ValueError('GitHub вернул некорректное дерево файлов.')
        paths[path] = entry
    return paths


def build(store, project, target, migration):
    assets = store.assets
    if migration is None:
        if any(asset_path(name, assets) is None for name in project_assets(project)):
            raise ValueError('В проекте есть недоступные медиафайлы.')
        static = deployment_manifest.mark(site_files(project, assets, public_root=target['url']), project)
    else:
        static = site_migration.staged_files(store, project['id'], project['revision'], migration,
                                            target['url'], MAX_BYTES, FILE_LIMIT - 1)
    static['.nojekyll'] = b''
    if len(static) > FILE_LIMIT:
        raise ValueError('Пакет GitHub Pages превышает предел в 400 файлов.')
    prefix = 'docs/' if target['folder'] == '/docs' else ''
    result = {}
    remaining = MAX_BYTES
    for name, value in static.items():
        if isinstance(value, Path):
            with value.open('rb') as stream:
                value = stream.read(remaining + 1)
        remaining -= len(value)
        if remaining < 0:
            raise ValueError('Пакет GitHub Pages превышает 12 МиБ.')
        result[prefix + name] = value
    return result


def blob_id(value):
    return sha1(b'blob %d\x00' % len(value) + value, usedforsecurity=False).hexdigest()


def ownership(db, project, target):
    saved = db.execute('''SELECT studio_id,owned,commit_oid FROM github_page_targets
                      WHERE repository_id=? AND branch=? AND folder=?''',
                       (target['repository_id'], target['branch'], target['folder'])).fetchone()
    if saved is None:
        return {}, None
    if saved['studio_id'] != project:
        raise Conflict('Этот источник Pages уже связан с другим проектом Studio.')
    return json.loads(saved['owned']), saved['commit_oid']


def differences(desired, remote, previous):
    paths = set(remote)
    folded = {}
    for path in paths:
        folded.setdefault(path.casefold(), set()).add(path)
    added, updated, removed, current = [], [], [], {}
    for path, digest in sorted(desired.items()):
        pieces = path.split('/')
        parents = ['/'.join(pieces[:index]) for index in range(1, len(pieces))]
        for parent in parents:
            if (parent in remote and remote[parent].get('type') != 'tree'
                    or folded.get(parent.casefold(), set()) - {parent}):
                raise Conflict('Путь GitHub занят: ' + parent)
        if folded.get(path.casefold(), set()) - {path}:
            raise Conflict('Имя файла отличается только регистром: ' + path)
        entry = remote.get(path)
        if entry is None:
            added.append(path)
            current[path] = digest
            continue
        if entry.get('type') != 'blob' or entry.get('mode') != '100644':
            raise Conflict('Путь GitHub занят: ' + path)
        actual = api.oid(entry.get('sha'))
        if actual == digest:
            if previous.get(path) == actual:
                current[path] = digest
            continue
        if previous.get(path) != actual:
            raise Conflict('Файл GitHub изменён вне Studio или принадлежит репозиторию: ' + path)
        updated.append(path)
        current[path] = digest
    for path, digest in sorted(previous.items()):
        if path in remote and path not in desired:
            old = remote[path]
            if old.get('type') != 'blob' or old.get('mode') != '100644' or old.get('sha') != digest:
                raise Conflict('Прежний файл Studio изменён в GitHub: ' + path)
            removed.append(path)
    return dict(added=added, updated=updated, removed=removed), current


def same_revision(db, studio, revision):
    row = db.execute('SELECT revision FROM projects WHERE id=?', (studio,)).fetchone()
    if row is None or row['revision'] != revision:
        raise Conflict('Проект изменился. Подготовьте новый план.')


def visible(row):
    plan = json.loads(row['body'])
    stage, detail = row['stage'], plan['detail']
    if stage == 'sending' and datetime.now(UTC) >= datetime.fromisoformat(plan['sent_at']) + SEND_TTL:
        stage, detail = 'unknown', 'Сверьте коммиты ветки перед повторной публикацией.'
    return {key: plan[key] for key in ('target', 'changes', 'checks', 'revision', 'verification', 'build_number', 'operation')} | {
        'id': row['id'], 'created': row['created'], 'stage': stage, 'detail': detail,
        'commit': row['commit_oid'], 'build': row['build'], 'migration': plan.get('migration')}


def get(db, studio, ident):
    if not isinstance(ident, str) or not IDENT.fullmatch(ident):
        raise ValueError('Выберите план GitHub Pages.')
    row = db.execute('SELECT * FROM github_page_jobs WHERE studio_id=? AND id=?', (studio, ident)).fetchone()
    if row is None:
        raise KeyError('План GitHub Pages не найден.')
    return row


def history(db, studio):
    return [visible(row) for row in db.execute('''SELECT * FROM github_page_jobs
        WHERE studio_id=? ORDER BY created DESC,rowid DESC LIMIT 30''', (studio,))]


def prepare(store, project, raw):
    revision = raw.get('revision')
    if type(revision) is not int or revision != project['revision']:
        raise Conflict('Откройте текущую ревизию перед публикацией.')
    repository, token = api.repository(raw.get('repository')), api.credentials(raw)
    target = inspect_target(repository, token)
    migration = raw.get('migration')
    static = build(store, project, target, migration)
    desired = {path: blob_id(data) for path, data in static.items()}
    with store.connect() as db:
        previous, previous_commit = ownership(db, project['id'], target)
    changes, current = differences(desired, tree(target, token), previous)
    if not any(changes.values()):
        raise ValueError('На GitHub уже находятся файлы этой сборки.')
    checks = audit_project(project, store.assets)
    checks['content'] = editorial.review(project)['warnings'][:10]
    plan = dict(revision=revision, target=target, checks=checks, changes=changes, desired=desired,
                previous=previous, previous_commit=previous_commit, owned=current,
                verification=None, detail='', build_number=None, operation='publish',
                pages=deployment_manifest.pages(project, markers=True), migration=migration)
    return save_plan(store, project['id'], plan)


def save_plan(store, studio, plan):
    ident, target = uuid4().hex, plan['target']
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        same_revision(db, studio, plan['revision'])
        if ownership(db, studio, target) != (plan['previous'], plan['previous_commit']):
            raise Conflict('Изменился список файлов предыдущей публикации.')
        db.execute('INSERT INTO github_page_jobs VALUES (?,?,?,?,?,?,?,NULL,NULL,?)',
                   (ident, studio, target['repository_id'], target['branch'], target['folder'],
                    datetime.now(UTC).isoformat(), 'prepared', json.dumps(plan, ensure_ascii=False)))
        return visible(get(db, studio, ident))


def prepare_rollback(store, project, raw):
    token, studio = api.credentials(raw), project['id']
    with store.connect() as db:
        job = get(db, studio, raw.get('plan'))
        applied = json.loads(job['body'])
        old_target = applied['target']
        previous, previous_commit = ownership(db, studio, old_target)
        if not job['commit_oid'] or previous_commit != job['commit_oid']:
            raise Conflict('Откат доступен для последнего коммита Studio в источнике Pages.')
        earlier = db.execute('SELECT body FROM github_page_jobs WHERE studio_id=? AND commit_oid=?',
                             (studio, applied['previous_commit'])).fetchone()
    target = inspect_target(old_target['repository'], token)
    if dict(target, head=old_target['head']) != old_target:
        raise Conflict('GitHub изменил источник или адрес Pages.')
    desired = applied['previous']
    changes, current = differences(desired, tree(target, token), previous)
    if not any(changes.values()):
        raise ValueError('Файлы предыдущего состояния уже находятся в ветке.')
    pages = json.loads(earlier['body'])['pages'] if earlier else []
    plan = dict(revision=project['revision'], target=target, checks=None, changes=changes, desired=desired,
                previous=previous, previous_commit=previous_commit, owned=current, pages=pages,
                verification=None, detail='', build_number=None, operation='rollback')
    return save_plan(store, studio, plan)


def restore_changes(plan, token):
    paths = plan['changes']['added'] + plan['changes']['updated']
    return read_blobs(plan['target']['repository'], {p: plan['desired'][p] for p in paths}, token)


def read_blobs(repository, files, token, remaining=MAX_BYTES):
    """Fetch immutable, bounded Git blobs and verify each object ID."""
    route = '/repos/' + repository + '/git/blobs/'
    restored = {}
    for path, oid in files.items():
        digest = api.oid(oid)
        blob = object_result(api.request(route + digest, token, limit=remaining * 2 + 1024))
        size, value = blob.get('size'), blob.get('content')
        if (type(size) is not int or not 0 <= size <= remaining or not isinstance(value, str)
                or blob.get('encoding') != 'base64' or blob.get('sha') != digest):
            raise ValueError('GitHub не вернул прежнее содержимое файла.')
        payload = b64decode(''.join(value.splitlines()), validate=True)
        if len(payload) != size or blob_id(payload) != digest:
            raise ValueError('GitHub вернул другую версию файла.')
        restored[path] = payload
        remaining -= size
    return restored


def persist(db, row, plan, stage, commit=None, build_state=None):
    db.execute('UPDATE github_page_jobs SET stage=?,commit_oid=?,build=?,body=? WHERE id=?',
               (stage, commit, build_state, json.dumps(plan, ensure_ascii=False), row['id']))
    return visible(get(db, row['studio_id'], row['id']))


def record_commit(db, row, plan, commit):
    target = plan['target']
    db.execute('''INSERT INTO github_page_targets VALUES (?,?,?,?,?,?)
        ON CONFLICT(repository_id,branch,folder) DO UPDATE SET owned=excluded.owned,commit_oid=excluded.commit_oid''',
               (target['repository_id'], target['branch'], target['folder'], row['studio_id'],
                json.dumps(plan['owned']), commit))
    plan['detail'] = ''
    return persist(db, row, plan, 'committed', commit, 'pending')


def publish(store, project, raw):
    ident, token = raw.get('plan'), api.credentials(raw)
    if raw.get('confirmed') is not True:
        raise ValueError('Подтвердите файлы и назначение GitHub Pages.')
    with store.connect() as db:
        row = get(db, project['id'], ident)
        if row['stage'] != 'prepared':
            return visible(row)
        plan = json.loads(row['body'])
    target = plan['target']
    if api.repository(raw.get('repository')).casefold() != target['repository'].casefold():
        raise ValueError('Подтвердите точное имя репозитория из плана.')
    if datetime.now(UTC) - datetime.fromisoformat(row['created']) > PLAN_TTL:
        raise Conflict('Срок подтверждения истёк. Подготовьте новый план.')
    if plan['revision'] != project['revision']:
        raise Conflict('Проект изменился. Подготовьте новый план.')
    if target != inspect_target(target['repository'], token):
        raise Conflict('GitHub изменил источник Pages, адрес или коммит ветки.')
    operation = plan['operation']
    if operation == 'rollback':
        static = restore_changes(plan, token)
    else:
        static = build(store, project, target, plan.get('migration'))
        if {path: blob_id(data) for path, data in static.items()} != plan['desired']:
            raise Conflict('Сборка изменилась. Подготовьте новый план.')
    changes = plan['changes']
    file_changes = {'additions': [dict(path=path, contents=b64encode(static[path]).decode('ascii'))
                                  for path in changes['added'] + changes['updated']],
                    'deletions': [dict(path=path) for path in changes['removed']]}
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = get(db, project['id'], ident)
        if row['stage'] != 'prepared':
            return visible(row)
        same_revision(db, project['id'], plan['revision'])
        if ownership(db, project['id'], target) != (plan['previous'], plan['previous_commit']):
            raise Conflict('Изменился список файлов предыдущей публикации.')
        clock = datetime.now(UTC)
        active = db.execute('''SELECT id FROM github_page_jobs WHERE repository_id=? AND branch=?
            AND stage='sending' AND json_extract(body,'$.sent_at')>? LIMIT 1''',
                            (target['repository_id'], target['branch'], (clock - SEND_TTL).isoformat())).fetchone()
        if active:
            raise Conflict('Studio уже отправляет коммит в эту ветку.')
        if clock - datetime.fromisoformat(row['created']) > PLAN_TTL:
            raise Conflict('Срок подтверждения истёк. Подготовьте новый план.')
        plan['sent_at'] = clock.isoformat()
        persist(db, row, plan, 'sending')
    stage, commit = 'committed', None
    try:
        subject = (f"SEO Hub Studio: roll back {plan['previous_commit'][:12]}" if operation == 'rollback'
                   else f"SEO Hub Studio: publish revision {plan['revision']}")
        commit = api.commit(target['repository'], target['branch'], target['head'], subject,
                            'Studio Pages plan ' + ident, file_changes, token)
    except api.Rejected as error:
        stage, plan['detail'] = 'failed', str(error)
    except ValueError:
        stage, plan['detail'] = 'unknown', 'Сверьте коммиты ветки перед повторной публикацией.'
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if commit:
            return record_commit(db, row, plan, commit)
        return persist(db, row, plan, stage)


def reconcile(store, row, plan, token):
    expected = plan['target']
    target = inspect_target(expected['repository'], token)
    if dict(target, head=expected['head']) != expected:
        raise Conflict('GitHub изменил источник или адрес Pages.')
    if target['head'] == expected['head']:
        return visible(row)
    route = '/repos/' + target['repository'] + '/git/commits/'
    record = object_result(api.request(route + target['head'], token))
    message, parents = record.get('message'), record.get('parents')
    if (not isinstance(message, str) or not message.rstrip().endswith('\n\nStudio Pages plan ' + row['id'])
            or not isinstance(parents, list) or len(parents) != 1 or not isinstance(parents[0], dict)
            or parents[0].get('sha') != expected['head']):
        return visible(row)
    files = tree(target, token, record)
    changes = plan['changes']
    if any(files.get(path, {}).get('sha') != plan['desired'][path]
           for path in changes['added'] + changes['updated']) or any(path in files for path in changes['removed']):
        return visible(row)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = get(db, row['studio_id'], row['id'])
        if row['commit_oid']:
            return visible(row)
        if ownership(db, row['studio_id'], expected) != (plan['previous'], plan['previous_commit']):
            raise Conflict('Изменился список файлов предыдущей публикации.')
        return record_commit(db, row, plan, target['head'])


def refresh(store, studio, raw):
    token = api.credentials(raw)
    with store.connect() as db:
        row = get(db, studio, raw.get('plan'))
        plan = json.loads(row['body'])
    if not row['commit_oid']:
        if visible(row)['stage'] == 'unknown':
            return reconcile(store, row, plan, token)
        raise ValueError('Для проверки сборки нужен подтверждённый коммит GitHub.')
    target = plan['target']
    metadata = object_result(api.request('/repos/' + target['repository'], token))
    if metadata.get('id') != target['repository_id']:
        raise Conflict('GitHub вернул другой репозиторий.')
    builds = api.request('/repos/' + target['repository'] + '/pages/builds?per_page=30', token)
    if not isinstance(builds, list):
        raise ValueError('GitHub вернул неожиданный список сборок.')
    latest = next((build for build in builds if isinstance(build, dict) and build.get('commit') == row['commit_oid']), {})
    status = latest.get('status')
    state = {'built': 'built', 'errored': 'errored', 'building': 'building', 'queued': 'pending'}.get(
        status if isinstance(status, str) else '', 'unknown')
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = get(db, studio, row['id'])
        current = json.loads(row['body'])
        number = latest.get('id')
        if (type(number) is int and number > 0 and
                (current['build_number'] is None or number > current['build_number'] or
                 (number == current['build_number'] and row['build'] not in ('built', 'errored')))):
            current['build_number'] = number
            error = latest.get('error')
            message = error.get('message') if isinstance(error, dict) else None
            if state == 'errored' and isinstance(message, str):
                current['detail'] = message.replace(token, '[скрыто]')[:300]
            else:
                current['detail'] = ''
            return persist(db, row, current, row['stage'], row['commit_oid'], state)
        return visible(row)


def verify(store, studio, ident):
    # Import locally because the common checker also reads the hosting adapters.
    from deployment_checks import check_page

    with store.connect() as db:
        row = get(db, studio, ident)
        if not row['commit_oid']:
            raise ValueError('Для проверки доступности нужен подтверждённый коммит GitHub.')
        plan = json.loads(row['body'])
    parts = urlsplit(plan['target']['url'])
    origin = parts.scheme + '://' + parts.netloc
    paths = [dict(page, path=parts.path.rstrip('/') + page['path']) for page in plan['pages'] or [{'path': '/'}]]
    with ThreadPoolExecutor(max_workers=5) as worker:
        pages = list(worker.map(lambda page: check_page(origin, page), paths))
    result = dict(at=datetime.now(UTC).isoformat(), pages=pages)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = get(db, studio, ident)
        current = json.loads(row['body'])
        current['verification'] = result
        return persist(db, row, current, row['stage'], row['commit_oid'], row['build'])
