"""Reviewable private GitHub snapshots of one project and its static sources.

Only project.json and site/ under a validated slot are managed. The app repository,
publish jobs, local profile, analytics and the sync journal are never copied.
"""
from base64 import b64encode
from datetime import UTC, datetime
from html import unescape
from io import BytesIO
import json
from pathlib import Path
import re
from threading import Lock
from time import monotonic
from urllib.parse import urlencode, quote, unquote
from uuid import uuid4
from zipfile import ZipFile

import backup
import github_api as api
from github_pages import (MAX_BYTES, FILE_LIMIT, blob_id, branch_name, differences,
                          object_result, read_blobs, same_revision, tree)
from render import asset_path, project_assets, site_files
from storage import clean, Conflict, Store

FORMAT = 'SEOHubStudio.project.v1'
MANIFEST = 'project.json'
SLOT = re.compile(r'[a-z0-9][a-z0-9_-]{0,59}')
SENSITIVE = re.compile(
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----|github_pat_|gh[opusr]_[\w-]{10,}|sk-(?:proj-)?[\w-]{12,}|'
    r'AIza[\w-]{25,}|AKIA[A-Z0-9]{16}|\bBearer\s+[\w./+=-]{6,}|'
    r'\b(?:token|access_token|api[_-]?key|password|passwd|secret|authorization|client_secret|'
    r'пароль|токен)\s*["\x27]?\s*[:=]\s*["\x27]?[^\s"\x27]+|'
    r'https?://[^/\s]+@|[\w.+-]+@[\w.-]+\.[a-z]{2,}|\b\d{7,12}:[\w-]{30,}|'
    r'\+\d(?:[ ()-]*\d){9,14}\b', re.I)
TTL = 900


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS sync_events (
        seq INTEGER PRIMARY KEY, project TEXT NOT NULL, revision INTEGER NOT NULL,
        repository TEXT NOT NULL, remote_id INTEGER NOT NULL, branch TEXT NOT NULL,
        slot TEXT NOT NULL, operation TEXT NOT NULL, oid TEXT NOT NULL,
        manifest TEXT NOT NULL, created TEXT NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS sync_events_project ON sync_events(project,seq DESC)')


def journal(store, project):
    if not isinstance(project, str):
        raise ValueError('Выберите проект.')
    store.get(project)
    with store.connect() as db:
        return [dict(row) for row in db.execute('''SELECT revision,repository,branch,slot,
            operation,oid,created FROM sync_events WHERE project=? ORDER BY seq DESC LIMIT 100''', (project,))]


def guard(text, token):
    decoded = unescape(unquote(text))
    if token in decoded or SENSITIVE.search(decoded):
        raise ValueError('В материалах обнаружены признаки секрета или контактных данных. Удалите их до синхронизации.')


def check_text(value, token):
    if isinstance(value, dict):
        for item in value.values():
            check_text(item, token)
    elif isinstance(value, list):
        for item in value:
            check_text(item, token)
    elif isinstance(value, str):
        guard(value, token)


def private_meta(meta, repository):
    meta = object_result(meta)
    name = api.repository(meta.get('full_name'))
    ident = meta.get('id')
    if (name.casefold() != repository.casefold() or type(ident) is not int or ident <= 0
            or meta.get('private') is not True or meta.get('visibility', 'private') != 'private'
            or meta.get('archived') or meta.get('disabled') or meta.get('has_pages') is not False):
        raise ValueError('Для синхронизации нужен отдельный приватный репозиторий без GitHub Pages.')
    return dict(repository=name, remote_id=ident, branch=branch_name(meta.get('default_branch')))


def create_repository(raw):
    if raw.get('confirmed') is not True:
        raise ValueError('Подтвердите создание приватного репозитория.')
    token = api.credentials(raw)
    name = api.repository(raw.get('repository'))
    guard(name, token)
    owner, repo = name.split('/')
    login = object_result(api.request('/user', token)).get('login')
    if not isinstance(login, str) or login.casefold() != owner.casefold():
        raise ValueError('Создание доступно только в личной учётной записи владельца токена.')
    response = api.request('/user/repos', token, dict(name=repo, private=True, auto_init=True))
    return private_meta(response, name)


def target_for(repository, slot, token):
    repository = api.repository(repository)
    if not isinstance(slot, str) or not SLOT.fullmatch(slot):
        raise ValueError('Папка проекта должна содержать от 1 до 60 латинских строчных букв, цифр, _ или -.')
    guard(repository + '/' + slot, token)
    route = '/repos/' + repository
    target = private_meta(api.request(route, token), repository)
    branch = target['branch']
    guard(branch, token)
    ref = object_result(api.request(route + '/git/ref/heads/' + quote(branch, safe='/'), token))
    obj = object_result(ref.get('object'))
    if ref.get('ref') != 'refs/heads/' + branch or obj.get('type') != 'commit':
        raise ValueError('GitHub не подтвердил основную ветку.')
    return dict(target, head=api.oid(obj.get('sha')), slot=slot, prefix='studio-sync/' + slot + '/')


def history(target, token):
    query = urlencode(dict(sha=target['head'], path=target['prefix'] + MANIFEST, per_page=30))
    result = api.request('/repos/' + target['repository'] + '/commits?' + query, token)
    if not isinstance(result, list) or len(result) > 30:
        raise ValueError('Не удалось прочитать историю проекта.')
    commits = []
    for item in result:
        record = object_result(item)
        stamp = object_result(object_result(record.get('commit')).get('committer')).get('date')
        if not isinstance(stamp, str) or len(stamp) > 40:
            raise ValueError('У коммита отсутствует дата.')
        commits.append(dict(oid=api.oid(record.get('sha')), date=datetime.fromisoformat(stamp).isoformat()))
    return commits


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def publishable(source):
    doc = clean(source)
    doc.pop('organization', None)
    return doc


def build(source, directory, token):
    doc = publishable(source)
    check_text(doc, token)
    files = site_files(doc, directory)
    for name in project_assets(doc):
        path = asset_path(name, directory)
        if not path or path.is_symlink():
            raise ValueError('Восстановите недостающие медиафайлы перед отправкой.')
        files['assets/' + name] = path
    if len(files) >= FILE_LIMIT:
        raise ValueError('В проекте слишком много файлов для GitHub Sync.')
    result = {}
    remaining = MAX_BYTES
    for name, body in files.items():
        if isinstance(body, Path):
            if body.is_symlink() or body.stat().st_size > remaining:
                raise ValueError('Проверьте размер и тип файлов синхронизации.')
            body = body.read_bytes()
        remaining -= len(body)
        if remaining < 0:
            raise ValueError('Размер проекта превышает 12 МиБ.')
        if token.encode() in body:
            raise ValueError('Ключ доступа обнаружен в файле. Отправка заблокирована.')
        if name.endswith(('.svg', '.txt')):
            guard(body.decode(), token)
        result['site/' + name] = body
    manifest = encode(dict(format=FORMAT, project=doc, files={k: blob_id(v) for k,v in result.items()}))
    if len(manifest) > min(remaining, 2 * 1024 * 1024):
        raise ValueError('Превышен предел размера проекта или project.json.')
    result[MANIFEST] = manifest
    return result


def snapshot(target, token):
    entries = tree(target, token)
    prefix = target['prefix']
    files = {}
    total = 0
    for path, row in entries.items():
        if not path.startswith(prefix) or row.get('type') == 'tree':
            continue
        size = row.get('size')
        if (row.get('mode') != '100644' or row.get('type') != 'blob'
                or type(size) is not int or size < 0 or len(files) >= FILE_LIMIT):
            raise Conflict('Папка содержит неподдерживаемые записи GitHub.')
        total += size
        files[path[len(prefix):]] = api.oid(row.get('sha'))
    if not files:
        return entries, {}, None
    if MANIFEST not in files or total > MAX_BYTES:
        raise Conflict('Выберите свободную папку или снимок Studio до 12 МиБ.')
    manifest = read_blobs(target['repository'], {MANIFEST: files[MANIFEST]}, token, 2*1024*1024)[MANIFEST]
    try:
        data = json.loads(manifest)
        doc = publishable(data['project'])
        paths = {k:v for k,v in files.items() if k != MANIFEST}
        if (set(data) != {'format','project','files'} or not paths or data.get('format') != FORMAT or 'site/index.html' not in paths
                or any(not re.fullmatch(r'site/(?:assets/)?[A-Za-z0-9._-]+', k) for k in paths)
                or data.get('files') != paths or data['project'] != doc):
            raise ValueError
        check_text(doc, token)
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise Conflict('Нарушена структура или изменены файлы снимка. Сверьте GitHub или выберите другую папку.') from exc
    return entries, files, doc


def restore_files(target, token, files, doc):
    desired = {}
    for name in project_assets(doc):
        if len(name.split('.')[0]) == 64:
            key = 'assets/' + name
            if 'site/' + key not in files:
                raise ValueError('В снимке отсутствует медиафайл.')
            desired[key] = files['site/' + key]
    media = read_blobs(target['repository'], desired, token)
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as archive:
        archive.writestr(MANIFEST, encode(dict(format=1, project=doc)))
        for key, payload in media.items():
            archive.writestr(key, payload)
    return backup.read_backup(buffer.getvalue())[1]


def summary(doc):
    if not doc:
        return None
    pages = [doc, *doc.get('pages', [])]
    return dict(name=doc['name'], title=doc['title'], base=doc['base'], pages=len(pages),
                blocks=sum(len(p['blocks']) for p in pages), media=len(project_assets(doc)),
                code=any(p.get('page_code') or any('code' in b['kind'] for b in p['blocks']) for p in pages))


def checkpoint(db, ident, target):
    row = db.execute('''SELECT seq,manifest FROM sync_events WHERE project=? AND remote_id=?
                        AND branch=? AND slot=? ORDER BY seq DESC LIMIT 1''',
                     (ident, target['remote_id'], target['branch'], target['slot'])).fetchone()
    return tuple(row) if row else (0, None)


def log(db, ident, revision, target, action, oid, manifest):
    db.execute('''INSERT INTO sync_events(project,revision,repository,remote_id,branch,slot,
               operation,oid,manifest,created) VALUES(?,?,?,?,?,?,?,?,?,?)''',
               (ident, revision, target['repository'], target['remote_id'], target['branch'],
                target['slot'], action, oid, manifest, datetime.now(UTC).isoformat()))


def compare(base, local, remote):
    if local == remote:
        return 'equal'
    if not remote:
        return 'deleted' if base else 'new'
    if not base:
        return 'unrelated'
    if remote == base:
        return 'local'
    return 'remote' if local == base else 'conflict'


class Sync:
    def __init__(self, store):
        self.store = store
        self.lock = Lock()
        self.plans = {}

    def prepare(self, raw):
        ident, revision = raw.get('id'), raw.get('revision')
        if not isinstance(ident, str) or type(revision) is not int:
            raise ValueError('Выберите сохранённую версию проекта.')
        project = self.store.get(ident)
        if project['revision'] != revision:
            raise Conflict('Откройте последнюю версию проекта.')
        token = api.credentials(raw)
        target = target_for(raw.get('repository'), raw.get('slot'), token)
        commits = history(target, token)
        selected = raw.get('commit', '')
        if selected != '' and selected not in [row['oid'] for row in commits]:
            raise ValueError('Выберите коммит из истории этой папки.')
        source = dict(target, head=selected or target['head'])
        entries, remote, doc = snapshot(source, token)
        if selected and not doc:
            raise ValueError('В этом коммите нет сохранённого проекта.')
        prefix = target['prefix']
        local_error = ''
        try:
            files = build(project, self.store.assets, token)
        except ValueError as error:
            if not doc:
                raise
            files, local_error = {}, str(error)
        local = {path:blob_id(data) for path,data in files.items()}
        changes = None
        if files and not selected:
            changes, _ = differences({prefix+k:v for k,v in local.items()}, entries,
                                     {prefix+k:v for k,v in remote.items()})
        with self.store.connect() as db:
            base = checkpoint(db, ident, target)
        state = 'history' if selected else compare(base[1], local.get(MANIFEST), remote.get(MANIFEST))
        actions = ['copy', 'pull'] if doc else []
        if local_error:
            actions = ['copy']
        if changes and any(changes.values()):
            actions.append('push')
        if state == 'equal':
            actions = ['copy', 'link']
        plan = dict(id=ident, revision=revision, target=target, selected=selected, base=base,
                    actions=actions, local=local, remote=remote, changes=changes, state=state)
        key = uuid4().hex
        with self.lock:
            self.plans = {k:v for k,v in self.plans.items() if v[0] > monotonic()}
            if len(self.plans) >= 60:
                self.plans.pop(next(iter(self.plans)))
            self.plans[key] = (monotonic()+TTL, plan)
        current = publishable(project)
        fields = sorted(k for k in set(current) | set(doc or {}) if current.get(k) != (doc or {}).get(k))
        return dict(plan=key, target=target, selected=selected, state=state, history=commits,
                    local=summary(project), remote=summary(doc), changes=changes, fields=fields,
                    actions=actions, bytes=sum(map(len, files.values())), local_error=local_error)

    def apply(self, raw):
        if raw.get('confirmed') is not True:
            raise ValueError('Проверьте версии и подтвердите действие.')
        token = api.credentials(raw)
        action, key = raw.get('action'), raw.get('plan')
        with self.lock:
            entry = self.plans.get(key) if isinstance(key, str) else None
        if not entry or entry[0] < monotonic():
            raise Conflict('Сравните версии ещё раз. План недоступен.')
        plan = entry[1]
        target = plan['target']
        ident, revision = plan['id'], plan['revision']
        if (action not in plan['actions'] or raw.get('id') != ident or raw.get('slot') != target['slot']
                or api.repository(raw.get('repository')).casefold() != target['repository'].casefold()):
            raise Conflict('Действие или назначение отличаются от плана.')
        if action == 'push' and raw.get('reviewed') is not True:
            raise ValueError('Подтвердите проверку материалов на наличие конфиденциальных данных.')
        if ((action == 'push' and plan['state'] != 'new') or action == 'pull') and raw.get('replace') is not True:
            raise Conflict('Для замены версии требуется отдельное подтверждение.')
        project = self.store.get(ident)
        if project['revision'] != revision:
            raise Conflict('Изменена локальная версия. Повторите сравнение.')
        if target != target_for(target['repository'], target['slot'], token):
            raise Conflict('Репозиторий или ветка изменились. Повторите сравнение.')
        commit = plan['selected'] or target['head']
        manifest = plan['remote'].get(MANIFEST)
        media = {}
        if action == 'push':
            files = build(project, self.store.assets, token)
            if {k:blob_id(v) for k,v in files.items()} != plan['local']:
                raise Conflict('Состав файлов изменился. Повторите сравнение.')
            changes = plan['changes']
            payload = dict(additions=[dict(path=path, contents=b64encode(files[path[len(target['prefix']):]]).decode())
                                      for path in changes['added'] + changes['updated']],
                           deletions=[dict(path=path) for path in changes['removed']])
        elif action in ('pull','copy'):
            _, remote, doc = snapshot(dict(target, head=commit), token)
            if remote != plan['remote'] or not doc:
                raise Conflict('Снимок не соответствует плану.')
            media = restore_files(target, token, remote, doc)
        with self.lock:
            if self.plans.pop(key, None) is not entry or entry[0] < monotonic():
                raise Conflict('План уже выполнен или устарел.')
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            same_revision(db, ident, revision)
            if checkpoint(db, ident, target) != plan['base']:
                raise Conflict('С момента сравнения выполнена другая синхронизация.')
            if action in ('pull','copy'):
                for name, data in media.items():
                    path = self.store.assets / name
                    if path.is_symlink() or (path.exists() and path.read_bytes() != data):
                        raise Conflict('Медиафайл в профиле повреждён.')
                    backup.write_asset(self.store.assets, name, data)
                if action == 'pull':
                    if 'organization' in project:
                        doc['organization'] = project['organization']
                    revision = Store.save_in_transaction(db, ident, doc, revision, 'sync_pull')['revision']
                else:
                    ident, revision = Store.insert(db, doc, 'sync_copy'), 1
            if action != 'push':
                log(db, ident, revision, target, action, commit, manifest)
        if action == 'push':
            try:
                commit = api.commit(target['repository'], target['branch'], target['head'],
                                    f'SEO Hub Studio project revision {revision}', 'Sync ' + key, payload, token)
            except api.Rejected as exc:
                raise Conflict('GitHub отклонил запись. Проверьте ветку и права, затем сравните версии.') from exc
            except ValueError as exc:
                raise Conflict('Статус записи неизвестен. Сверьте историю коммитов перед повтором.') from exc
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                if checkpoint(db, ident, target) == plan['base']:
                    log(db, ident, revision, target, action, commit, plan['local'][MANIFEST])
        return dict(id=ident, revision=revision, oid=commit, action=action)
