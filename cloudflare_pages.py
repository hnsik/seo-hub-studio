"""Cloudflare Pages Direct Upload previews for existing projects."""
from base64 import b64encode
from datetime import UTC, datetime
from http.client import HTTPSConnection, HTTPException
import json
import mimetypes
from pathlib import Path
import re
from uuid import uuid4

import deployment_manifest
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
        status TEXT NOT NULL, url TEXT NOT NULL, created TEXT NOT NULL
    )''')

def history(db, studio):
    return [dict(row) for row in db.execute(
        'SELECT * FROM cf_deployments WHERE studio_id=? ORDER BY created DESC LIMIT 50', (studio,))]

def get(db, studio, ident):
    row = db.execute('SELECT * FROM cf_deployments WHERE studio_id=? AND id=?', (studio, ident)).fetchone()
    if not row:
        raise KeyError('Деплой Cloudflare не найден.')
    return dict(row)

def record(db, studio, result):
    inserted = db.execute('INSERT INTO cf_deployments VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING',
               (result['id'], studio['id'], studio['revision'], result['account'], result['project'],
                result['branch'], result['status'], result['url'], datetime.now(UTC).isoformat())).rowcount
    if inserted:
        deployment_manifest.record(db, 'cloudflare', result['id'], studio)
    return get(db, studio['id'], result['id'])

def update(db, old, result):
    db.execute('''UPDATE cf_deployments SET status=?,url=?
                  WHERE id=? AND status NOT IN ('SUCCESS','FAILURE','CANCELED','SKIPPED')''',
               (result['status'], result['url'] or old['url'], old['id']))
    return get(db, old['studio_id'], old['id'])

def token_from(raw):
    value = raw.get('token', '')
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{8,2048}', value):
        raise ValueError('Введите API Token Cloudflare с правом Pages Write.')
    return value

def api(method, path, token, body=None, content_type='application/json'):
    connector = HTTPSConnection('api.cloudflare.com', timeout=25)
    if body is not None and not isinstance(body, bytes):
        body = json.dumps(body).encode()
    try:
        connector.request(method, '/client/v4' + path, body, {
            'Authorization': 'Bearer ' + token, 'Content-Type': content_type,
            'Accept': 'application/json', 'User-Agent': 'SEOHubStudio',
        })
        response = connector.getresponse()
        if response.status in {401, 403}:
            raise ValueError('Cloudflare отклонил токен или права на проект.')
        if response.status == 404:
            raise ValueError('Проект или деплой Cloudflare не найден.')
        if response.status == 429:
            raise ValueError('Cloudflare ограничил частоту запросов.')
        if not 200 <= response.status < 300:
            raise ValueError(f'Cloudflare вернул HTTP {response.status}.')
        data = response.read(1_048_577)
        if len(data) > 1_048_576:
            raise ValueError('Слишком большой ответ Cloudflare.')
        try:
            decoded = json.loads(data)
        except (ValueError, UnicodeError) as exc:
            raise ValueError('Cloudflare вернул ответ неожиданного формата.') from exc
        if not isinstance(decoded, dict) or decoded.get('success') is not True:
            raise ValueError('Cloudflare отклонил операцию. Проверьте проект, права и лимиты.')
        return decoded.get('result')
    except (OSError, HTTPException) as exc:
        raise ValueError('Соединение прервано. Проверьте историю деплоев Cloudflare перед повтором.') from exc
    finally:
        connector.close()

def files_for(project, directory):
    if any(not asset_path(name, directory) for name in project_assets(project)):
        raise ValueError('В проекте есть недоступные медиафайлы.')
    files = deployment_manifest.mark(site_files(dict(project, base=''), directory), project)
    sizes = [value.stat().st_size if isinstance(value, Path) else len(value) for value in files.values()]
    if any(size > MAX_FILE for size in sizes) or sum(sizes) > MAX_TOTAL:
        raise ValueError('Cloudflare Preview поддерживает файлы до 16 МБ и сайт до 32 МБ.')
    return files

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

def summarize(data, expected=None):
    if not isinstance(data, dict) or not isinstance(data.get('id'), str) or not DEPLOYMENT.fullmatch(data['id']):
        raise ValueError('Cloudflare не вернул корректный идентификатор деплоя.')
    if expected and data['id'] != expected:
        raise ValueError('Cloudflare вернул другой деплой.')
    if data.get('environment') != 'preview':
        raise ValueError('Cloudflare не подтвердил среду Preview.')
    latest = data.get('latest_stage') or {}
    status = latest.get('status', 'unknown').upper() if isinstance(latest, dict) and isinstance(latest.get('status'), str) else 'UNKNOWN'
    if status == 'SUCCESS' and latest.get('name') != 'deploy':
        status = 'ACTIVE'
    url = data.get('url', '')
    return dict(id=data['id'], status=status, url=url if isinstance(url, str) and PREVIEW_URL.fullmatch(url) else '')

def destination(raw):
    account, name = raw.get('account', ''), raw.get('project', '')
    if not isinstance(account, str) or not ACCOUNT.fullmatch(account) or not isinstance(name, str) or not PROJECT.fullmatch(name):
        raise ValueError('Укажите Account ID и имя существующего проекта Cloudflare Pages.')
    return account, name


def verify_preview(project_id, account, name, token):
    path = f'/accounts/{account}/pages/projects/{name}'
    remote = api('GET', path, token)
    if not isinstance(remote, dict) or remote.get('name') != name or remote.get('source'):
        raise ValueError('Выберите существующий проект Cloudflare Pages в режиме Direct Upload.')
    branch = 'seo-hub-preview-' + project_id[:12]
    production = remote.get('production_branch')
    if not isinstance(production, str) or not production or branch.casefold() == production.casefold():
        raise ValueError('Не удалось подтвердить отдельную ветку Preview.')
    return branch


def send_preview(account, name, branch, token, files, *, before_submit=None):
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
    payload, mime = multipart({'manifest': json.dumps(manifest), 'branch': branch},
                              {'_headers': b'/*\n  X-Robots-Tag: noindex\n'})
    if before_submit is not None:
        before_submit()
    response = api('POST', path + '/deployments', token, payload, mime)
    return dict(summarize(response), account=account, project=name, branch=branch)


def publish(project, directory, raw):
    token = token_from(raw)
    account, name = destination(raw)
    branch = verify_preview(project['id'], account, name, token)
    return send_preview(account, name, branch, token, files_for(project, directory))

def refresh(old, raw):
    token = token_from(raw)
    path = f"/accounts/{old['account']}/pages/projects/{old['project']}/deployments/{old['id']}"
    return summarize(api('GET', path, token), old['id'])
