"""Cloudflare Pages Direct Upload for existing projects."""
from base64 import b64encode
from datetime import UTC, datetime
from hashlib import sha256
import json
import mimetypes
from pathlib import Path
import re
from uuid import uuid4

import deployment_manifest
from cloudflare_api import request as api, token_from as api_token
from render import asset_path, project_assets, site_files

MAX_TOTAL = 32 * 1024 * 1024
MAX_FILE = 16 * 1024 * 1024
ACCOUNT = re.compile(r'[A-Fa-f0-9]{32}\Z')
PROJECT = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,56}[a-z0-9])?\Z')
DEPLOYMENT = re.compile(r'[a-fA-F0-9-]{36}\Z')
PREVIEW_URL = re.compile(r'https://[a-z0-9-]{1,63}\.[a-z0-9-]{1,63}\.pages\.dev/?\Z')
DONE = {'SUCCESS', 'FAILURE', 'CANCELED', 'SKIPPED'}

def create_tables(db):
    deployment_manifest.create_tables(db)
    db.execute('''CREATE TABLE IF NOT EXISTS cf_deployments (
        id TEXT PRIMARY KEY, studio_id TEXT NOT NULL, revision INTEGER NOT NULL,
        account TEXT NOT NULL, project TEXT NOT NULL, branch TEXT NOT NULL,
        status TEXT NOT NULL, url TEXT NOT NULL, created TEXT NOT NULL,
        mode TEXT NOT NULL DEFAULT 'preview', domain TEXT NOT NULL DEFAULT ''
    )''')
    columns = {column[1] for column in db.execute('PRAGMA table_info(cf_deployments)')}
    if 'mode' not in columns:
        db.execute("ALTER TABLE cf_deployments ADD COLUMN mode TEXT NOT NULL DEFAULT 'preview'")
    if 'domain' not in columns:
        db.execute("ALTER TABLE cf_deployments ADD COLUMN domain TEXT NOT NULL DEFAULT ''")

def history(db, studio):
    return [dict(row) for row in db.execute(
        'SELECT * FROM cf_deployments WHERE studio_id=? ORDER BY created DESC LIMIT 50', (studio,))]

def get(db, studio, ident):
    row = db.execute('SELECT * FROM cf_deployments WHERE studio_id=? AND id=?', (studio, ident)).fetchone()
    if not row:
        raise KeyError('Деплой Cloudflare не найден.')
    return dict(row)

def record(db, studio, result, *, pages=None):
    inserted = db.execute('''INSERT INTO cf_deployments(id,studio_id,revision,account,project,branch,status,url,created,mode,domain)
        VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING''',
               (result['id'], studio['id'], studio['revision'], result['account'], result['project'],
                result['branch'], result['status'], result['url'], datetime.now(UTC).isoformat(),
                result.get('mode', 'preview'), result.get('domain', ''))).rowcount
    if inserted:
        if pages is None:
            deployment_manifest.record(db, 'cloudflare', result['id'], studio)
        else:
            db.execute('INSERT INTO deployment_manifests VALUES (?,?,?)', ('cloudflare', result['id'], json.dumps(pages)))
    return get(db, studio['id'], result['id'])

def update(db, old, result):
    db.execute('''UPDATE cf_deployments SET status=?,url=?
                  WHERE id=? AND status NOT IN ('SUCCESS','FAILURE','CANCELED','SKIPPED')''',
               (result['status'], result['url'] or old['url'], old['id']))
    return get(db, old['studio_id'], old['id'])

def token_from(raw):
    return api_token(raw, 'Pages Write')

def files_for(project, directory, *, domain=''):
    if any(not asset_path(name, directory) for name in project_assets(project)):
        raise ValueError('В проекте есть недоступные медиафайлы.')
    files = deployment_manifest.mark(site_files(dict(project, base='https://' + domain if domain else ''), directory), project)
    sizes = [value.stat().st_size if isinstance(value, Path) else len(value) for value in files.values()]
    if any(size > MAX_FILE for size in sizes) or sum(sizes) > MAX_TOTAL:
        raise ValueError('Cloudflare Pages поддерживает файлы до 16 МБ и сайт до 32 МБ.')
    return files


def bundle(project, directory, *, domain=''):
    files = {}
    remaining = MAX_TOTAL
    for name, value in files_for(project, directory, domain=domain).items():
        allowed = min(remaining, MAX_FILE)
        if isinstance(value, Path):
            with value.open('rb') as stream:
                value = stream.read(allowed + 1)
        if len(value) > allowed:
            raise ValueError('Превышен лимит размера файлов для Cloudflare Pages.')
        remaining -= len(value)
        files[name] = value
    manifest = sorted((name, sha256(data).hexdigest()) for name, data in files.items())
    return files, sha256(json.dumps(manifest, separators=(',', ':')).encode()).hexdigest()

def pack(files):
    try:
        from blake3 import blake3
    except ImportError as exc:
        raise ValueError('Для Cloudflare установите зависимость из requirements-cloudflare.txt.') from exc
    manifest, assets = {}, {}
    for name, value in files.items():
        data = b64encode(value.read_bytes() if isinstance(value, Path) else value)
        key = blake3(data + Path(name).suffix.lstrip('.').encode()).hexdigest()[:32]
        manifest['/' + name] = key
        content_type = 'image/avif' if name.endswith('.avif') else mimetypes.guess_type(name)[0]
        assets[key] = {'key': key, 'value': data.decode(), 'base64': True,
                       'metadata': {'contentType': content_type or 'application/octet-stream'}}
    return manifest, assets

def multipart(fields, files):
    boundary = uuid4().hex
    chunks = []
    for key, value in fields.items():
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'.encode())
        chunks.extend((value.encode(), b'\r\n'))
    for key, value in files.items():
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; filename="{key}"\r\nContent-Type: text/plain\r\n\r\n'.encode())
        chunks.extend((value, b'\r\n'))
    chunks.append(f'--{boundary}--\r\n'.encode())
    return b''.join(chunks), 'multipart/form-data; boundary=' + boundary

def summarize(data, expected=None, *, mode='preview', project=''):
    if not isinstance(data, dict) or not isinstance(data.get('id'), str) or not DEPLOYMENT.fullmatch(data['id']):
        raise ValueError('Cloudflare не вернул корректный идентификатор деплоя.')
    if expected and data['id'] != expected:
        raise ValueError('Cloudflare вернул другой деплой.')
    if data.get('environment') != mode:
        raise ValueError('Cloudflare вернул деплой из другой среды Pages.')
    latest = data.get('latest_stage') or {}
    status = latest.get('status', 'unknown').upper() if isinstance(latest, dict) and isinstance(latest.get('status'), str) else 'UNKNOWN'
    if status == 'SUCCESS' and latest.get('name') != 'deploy':
        status = 'ACTIVE'
    url = data.get('url', '')
    allowed = isinstance(url, str) and PREVIEW_URL.fullmatch(url)
    if allowed and project:
        allowed = url.rstrip('/').endswith('.' + project + '.pages.dev')
    return dict(id=data['id'], status=status, url=url if allowed else '')

def destination(raw):
    account, name = raw.get('account', ''), raw.get('project', '')
    if not isinstance(account, str) or not ACCOUNT.fullmatch(account) or not isinstance(name, str) or not PROJECT.fullmatch(name):
        raise ValueError('Укажите Account ID и имя существующего проекта Cloudflare Pages.')
    return account, name


def target_project(account, name, token):
    path = f'/accounts/{account}/pages/projects/{name}'
    remote = api('GET', path, token)
    if not isinstance(remote, dict) or remote.get('name') != name or remote.get('source'):
        raise ValueError('Выберите существующий проект Cloudflare Pages в режиме Direct Upload.')
    return remote


def verify_preview(project_id, account, name, token):
    remote = target_project(account, name, token)
    branch = 'seo-hub-preview-' + project_id[:12]
    production = remote.get('production_branch')
    if not isinstance(production, str) or not production or branch.casefold() == production.casefold():
        raise ValueError('Не удалось подтвердить отдельную ветку Preview.')
    return branch


def send_preview(account, name, branch, token, files, *, before_submit=None):
    return send(account, name, branch, token, files, before_submit=before_submit)


def send(account, name, branch, token, files, *, before_submit=None, operation=None):
    path = f'/accounts/{account}/pages/projects/{name}'
    manifest, assets = pack(files)
    issued = api('GET', path + '/upload-token', token)
    jwt = token_from({'token': issued.get('jwt', '')}) if isinstance(issued, dict) else ''
    if not jwt:
        raise ValueError('Cloudflare не выдал временный токен загрузки.')
    keys = list(assets)
    missing = api('POST', '/pages/assets/check-missing', jwt, {'hashes': keys})
    if not isinstance(missing, list) or any(not isinstance(key, str) or key not in assets for key in missing):
        raise ValueError('Cloudflare вернул неизвестный список файлов.')
    for key in dict.fromkeys(missing):
        api('POST', '/pages/assets/upload', jwt, [assets[key]])
    if missing:
        api('POST', '/pages/assets/upsert-hashes', jwt, {'hashes': keys})
    fields = {'manifest': json.dumps(manifest), 'branch': branch}
    if operation:
        fields['commit_message'] = operation
    payload, mime = multipart(fields, {} if operation else {'_headers': b'/*\n  X-Robots-Tag: noindex\n'})
    if before_submit is not None:
        before_submit()
    response = api('POST', path + '/deployments', token, payload, mime)
    mode = 'production' if operation else 'preview'
    return dict(summarize(response, mode=mode, project=name), account=account, project=name, branch=branch, mode=mode)


def publish(project, directory, raw):
    token = token_from(raw)
    account, name = destination(raw)
    branch = verify_preview(project['id'], account, name, token)
    return send_preview(account, name, branch, token, files_for(project, directory))

def refresh(old, raw):
    token = token_from(raw)
    path = f"/accounts/{old['account']}/pages/projects/{old['project']}/deployments/{old['id']}"
    return summarize(api('GET', path, token), old['id'], mode=old.get('mode', 'preview'), project=old['project'])


def logs(saved, raw):
    token = token_from(raw)
    account, project = destination(saved)
    ident = saved['id']
    if not DEPLOYMENT.fullmatch(ident):
        raise ValueError('Выберите сохранённый деплой Cloudflare.')
    path = f'/accounts/{account}/pages/projects/{project}/deployments/{ident}/history/logs'
    result = api('GET', path, token)
    rows = result.get('data') if isinstance(result, dict) else None
    if not isinstance(rows, list):
        raise ValueError('Cloudflare не вернул журнал деплоя.')
    lines = []
    for row in rows[-150:]:
        if isinstance(row, dict) and isinstance(row.get('line'), str):
            stamp = row.get('ts', '')
            lines.append(dict(text=row['line'].replace(token, '…')[:1600],
                              timestamp=stamp.replace(token, '…')[:40] if isinstance(stamp, str) else ''))
    return dict(lines=lines)
