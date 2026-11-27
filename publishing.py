"""Publish a saved site to an existing Vercel project."""
from base64 import b64encode
from datetime import UTC, datetime
from pathlib import Path
from http.client import HTTPSConnection, HTTPException
import json
import re
from urllib.parse import quote, urlencode, urlsplit

import deployment_manifest
from render import asset_path, project_assets, canonical, site_files

BODY_LIMIT = 3 * 1024 * 1024
PROJECT_ID = re.compile(r'prj_[A-Za-z0-9]{1,100}\Z')
TEAM_ID = re.compile(r'team_[A-Za-z0-9]{1,100}\Z')
DEPLOY_ID = re.compile(r'dpl_[A-Za-z0-9]{1,100}\Z')
DEPLOY_HOST = re.compile(r'[a-zA-Z0-9-]{1,63}\.vercel\.app\Z')
STATES = {'QUEUED', 'INITIALIZING', 'BUILDING', 'READY', 'ERROR', 'CANCELED', 'DELETED'}
FINAL_STATES = {'READY', 'ERROR', 'CANCELED', 'DELETED'}


class Rejected(ValueError):
    """A Vercel response explicitly refused the submitted request."""


def create_tables(db):
    deployment_manifest.create_tables(db)
    db.execute('''CREATE TABLE IF NOT EXISTS publications(
        id TEXT PRIMARY KEY, studio_id TEXT NOT NULL, revision INTEGER NOT NULL,
        target_project TEXT NOT NULL, team TEXT NOT NULL, status TEXT NOT NULL,
        url TEXT NOT NULL, created TEXT NOT NULL,
        mode TEXT NOT NULL DEFAULT 'preview', domain TEXT NOT NULL DEFAULT ''
    )''')
    fields = {row['name'] for row in db.execute('PRAGMA table_info(publications)')}
    if 'mode' not in fields:
        db.execute("ALTER TABLE publications ADD COLUMN mode TEXT NOT NULL DEFAULT 'preview'")
    if 'domain' not in fields:
        db.execute("ALTER TABLE publications ADD COLUMN domain TEXT NOT NULL DEFAULT ''")

def list_deployments(db, studio_id):
    return [dict(row) for row in db.execute(
        'SELECT * FROM publications WHERE studio_id=? ORDER BY created DESC LIMIT 50', (studio_id,))]

def get_deployment(db, studio_id, ident):
    row = db.execute('SELECT * FROM publications WHERE studio_id=? AND id=?', (studio_id, ident)).fetchone()
    if not row:
        raise KeyError('Деплой проекта не найден.')
    return dict(row)

def record(db, project, result, target, team):
    inserted = db.execute('''INSERT INTO publications(id,studio_id,revision,target_project,team,status,url,created,mode,domain)
                  VALUES (?,?,?,?,?,?,?,?,?,?)
                  ON CONFLICT(id) DO NOTHING''',
               (result['id'], project['id'], project['revision'], target, team,
                result['status'], result['url'], datetime.now(UTC).isoformat(),
                result.get('mode', 'preview'), result.get('domain', ''))).rowcount
    if inserted:
        deployment_manifest.record(db, 'vercel', result['id'], project)
    return get_deployment(db, project['id'], result['id'])

def update(db, previous, result):
    db.execute('''UPDATE publications SET status=?,url=?
                  WHERE id=? AND status NOT IN ('READY','ERROR','CANCELED','DELETED')''',
               (result['status'], result['url'] or previous['url'], previous['id']))
    return get_deployment(db, previous['studio_id'], previous['id'])

def access_token(raw):
    token = raw.get('token', '')
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{8,512}', token):
        raise ValueError('Введите действующий Access Token Vercel.')
    return token


def destination(raw, include_project=False):
    team = raw.get('team', '')
    target = raw.get('target', '')
    if not isinstance(team, str) or team and not TEAM_ID.fullmatch(team):
        raise ValueError('Team ID должен начинаться с team_.')
    if include_project and (not isinstance(target, str) or not PROJECT_ID.fullmatch(target)):
        raise ValueError('Укажите Project ID существующего проекта Vercel, начиная с prj_.')
    return team, target

def api_request(method, path, token, team='', data=None, *, empty_ok=False):
    if team:
        path += ('&' if '?' in path else '?') + urlencode({'teamId': team})
    body = None if data is None else json.dumps(data, ensure_ascii=True).encode()
    connection = HTTPSConnection('api.vercel.com', timeout=25)
    try:
        connection.request(method, path, body, {
            'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json',
            'Accept': 'application/json', 'User-Agent': 'SEOHubStudio'
        })
        response = connection.getresponse()
        if not 200 <= response.status < 300:
            descriptions = {
                400: 'Vercel отклонил параметры деплоя.',
                401: 'Vercel отклонил токен.',
                402: 'Vercel требует проверить оплату аккаунта.',
                403: 'У токена нет доступа к проекту или команде.',
                404: 'Vercel не нашёл проект или деплой в указанной области.',
                409: 'В Vercel уже выполняется переключение Production.',
                410: 'Запрошенный деплой больше недоступен.',
                413: 'Vercel отклонил размер запроса.',
                422: 'Vercel не разрешил операцию для выбранного деплоя или тарифа.',
                429: 'Vercel ограничил частоту запросов. Повторите позже.',
            }
            error = Rejected if response.status in descriptions else ValueError
            raise error(descriptions.get(response.status, f'Vercel вернул HTTP {response.status}.'))
        content = response.read(1_048_577)
        if empty_ok and not content:
            return {}
        if len(content) > 1_048_576:
            raise ValueError('Vercel прислал слишком большой ответ.')
        try:
            parsed = json.loads(content)
        except (ValueError, UnicodeError) as exc:
            raise ValueError('Vercel прислал ответ неожиданного формата.') from exc
        if not isinstance(parsed, dict):
            raise ValueError('Vercel прислал ответ неожиданного формата.')
        return parsed
    except (OSError, HTTPException) as exc:
        if method == 'POST':
            raise ValueError('Связь с Vercel прервалась. Проверьте вкладку Deployments в Vercel перед повтором.') from exc
        raise ValueError('Не удалось связаться с Vercel.') from exc
    finally:
        connection.close()

def deployment_files(project, directory, production):
    if any(not asset_path(name, directory) for name in project_assets(project)):
        raise ValueError('В проекте есть недоступные медиа. Сначала замените или уберите их.')
    files = deployment_manifest.mark(site_files(project if production else dict(project, base=''), directory), project)
    if not production:
        files['vercel.json'] = json.dumps({'headers': [{'source': '/(.*)', 'headers': [
            {'key': 'X-Robots-Tag', 'value': 'noindex'}
        ]}]}).encode()
    if sum(value.stat().st_size if isinstance(value, Path) else len(value)
           for value in files.values()) > BODY_LIMIT:
        raise ValueError('Встроенная публикация поддерживает до 3 МБ файлов. Для больших сайтов используйте ZIP.')
    return [{'file': filename,
             'data': b64encode(value.read_bytes() if isinstance(value, Path) else value).decode(),
             'encoding': 'base64'} for filename, value in files.items()]

def preview_files(project, directory):
    return deployment_files(project, directory, False)

def production_domain(project, confirmation):
    address = canonical(project)
    parts = urlsplit(address)
    if parts.scheme != 'https' or not parts.hostname or parts.port not in (None, 443):
        raise ValueError('Для Production сохраните HTTPS-адрес домена в SEO-настройках проекта.')
    host = parts.hostname.encode('idna').decode('ascii').lower()
    if not isinstance(confirmation, str) or confirmation.strip().lower() != host:
        raise ValueError('Для Production введите домен в точности как в SEO-адресе проекта.')
    return host

def summarize(response, expected=None):
    ident = response.get('id', '')
    if not isinstance(ident, str) or not DEPLOY_ID.fullmatch(ident) or expected and ident != expected:
        raise ValueError('Vercel не вернул ожидаемый ID деплоя.')
    host = response.get('url')
    state = response.get('readyState')
    return {
        'id': ident, 'status': state if isinstance(state, str) and state in STATES else 'UNKNOWN',
        'url': 'https://' + host if isinstance(host, str) and DEPLOY_HOST.fullmatch(host) else '',
    }

def verify_target(token, team, target, domain=''):
    existing = api_request('GET', '/v9/projects/' + target, token, team)
    name = existing.get('name')
    if existing.get('id') != target or not isinstance(name, str) or not re.fullmatch(r'[a-z0-9_.-]{1,100}', name):
        raise ValueError('Не удалось подтвердить существующий проект Vercel.')
    if domain:
        verify_domain(token, team, target, domain)
    return name


def verify_domain(token, team, target, domain):
    info = api_request('GET', '/v9/projects/' + target + '/domains/' + quote(domain, safe=''), token, team)
    if (info.get('name') != domain or info.get('verified') is not True or
            info.get('gitBranch') or info.get('redirect') or info.get('customEnvironmentId')):
        raise ValueError('Домен должен быть подтверждён и назначен Production этого проекта Vercel.')


def submit(token, team, target, name, mode, domain, files):
    body = {
        'name': name, 'project': target, 'files': files,
        'projectSettings': {'framework': None, 'buildCommand': None, 'installCommand': None,
                            'outputDirectory': None, 'rootDirectory': None},
    }
    if mode == 'production':
        body['target'] = 'production'
    result = api_request('POST', '/v13/deployments', token, team, body)
    return dict(summarize(result), mode=mode, domain=domain)


def environment(raw):
    mode = raw.get('mode', 'preview')
    if mode not in ('preview', 'production'):
        raise ValueError('Неизвестная среда публикации.')
    return mode


def publish(project, directory, raw):
    token = access_token(raw)
    team, target = destination(raw, include_project=True)
    mode = environment(raw)
    domain = production_domain(project, raw.get('confirmation')) if mode == 'production' else ''
    files = deployment_files(project, directory, mode == 'production')
    name = verify_target(token, team, target, domain)
    return submit(token, team, target, name, mode, domain, files), target, team

def refresh(deployment, raw):
    token = access_token(raw)
    destination(raw)
    ident = deployment['id']
    return summarize(api_request('GET', '/v13/deployments/' + ident, token, deployment['team']), ident)
