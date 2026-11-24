"""Publish a saved page to a Vercel Preview deployment."""
from base64 import b64encode
from datetime import UTC, datetime
from http.client import HTTPSConnection, HTTPException
import json
import re
from urllib.parse import urlencode

from render import WEB, asset_path, render

BODY_LIMIT = 3 * 1024 * 1024
PROJECT_ID = re.compile(r'prj_[A-Za-z0-9]{1,100}\Z')
TEAM_ID = re.compile(r'team_[A-Za-z0-9]{1,100}\Z')
DEPLOY_ID = re.compile(r'dpl_[A-Za-z0-9]{1,100}\Z')
DEPLOY_HOST = re.compile(r'[a-zA-Z0-9-]{1,63}\.vercel\.app\Z')
STATES = {'QUEUED', 'INITIALIZING', 'BUILDING', 'READY', 'ERROR', 'CANCELED', 'DELETED'}
FINAL_STATES = {'READY', 'ERROR', 'CANCELED', 'DELETED'}

def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS publications(
        id TEXT PRIMARY KEY, studio_id TEXT NOT NULL, revision INTEGER NOT NULL,
        target_project TEXT NOT NULL, team TEXT NOT NULL, status TEXT NOT NULL,
        url TEXT NOT NULL, created TEXT NOT NULL
    )''')

def list_deployments(db, studio_id):
    return [dict(row) for row in db.execute(
        'SELECT * FROM publications WHERE studio_id=? ORDER BY created DESC LIMIT 50', (studio_id,))]

def get_deployment(db, studio_id, ident):
    row = db.execute('SELECT * FROM publications WHERE studio_id=? AND id=?', (studio_id, ident)).fetchone()
    if not row:
        raise KeyError('Деплой проекта не найден.')
    return dict(row)

def record(db, project, result, target, team):
    db.execute('''INSERT INTO publications VALUES (?,?,?,?,?,?,?,?)
                  ON CONFLICT(id) DO NOTHING''',
               (result['id'], project['id'], project['revision'], target, team,
                result['status'], result['url'], datetime.now(UTC).isoformat()))
    return get_deployment(db, project['id'], result['id'])

def update(db, previous, result):
    db.execute('''UPDATE publications SET status=?,url=?
                  WHERE id=? AND status NOT IN ('READY','ERROR','CANCELED','DELETED')''',
               (result['status'], result['url'] or previous['url'], previous['id']))
    return get_deployment(db, previous['studio_id'], previous['id'])

def credentials(raw, include_project=False):
    token = raw.get('token', '')
    team = raw.get('team', '')
    target = raw.get('target', '')
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{8,512}', token):
        raise ValueError('Введите действующий Access Token Vercel.')
    if not isinstance(team, str) or team and not TEAM_ID.fullmatch(team):
        raise ValueError('Team ID должен начинаться с team_.')
    if include_project and (not isinstance(target, str) or not PROJECT_ID.fullmatch(target)):
        raise ValueError('Укажите Project ID существующего проекта Vercel, начиная с prj_.')
    return token, team, target

def api_request(method, path, token, team='', data=None):
    if team:
        path += '?' + urlencode({'teamId': team})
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
                413: 'Vercel отклонил размер запроса.',
                429: 'Vercel ограничил частоту запросов. Повторите позже.',
            }
            raise ValueError(descriptions.get(response.status, f'Vercel вернул HTTP {response.status}.'))
        content = response.read(1_048_577)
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

def preview_files(project, directory):
    for block in project['blocks']:
        # Missing assets are also reported by the editor audit.
        if block['image']:
            if not asset_path(block['image'], directory):
                raise ValueError('В проекте есть недоступные медиа. Сначала замените или уберите их.')
    html, assets = render(dict(project, base=''), directory)
    files = {
        'index.html': html.encode(), 'site.css': (WEB / 'site.css').read_bytes(),
        'robots.txt': b'User-agent: *\nDisallow: /\n',
        'vercel.json': json.dumps({'headers': [{'source': '/(.*)', 'headers': [
            {'key': 'X-Robots-Tag', 'value': 'noindex'}
        ]}]}).encode(),
    }
    if sum(path.stat().st_size for path in assets) + sum(map(len, files.values())) > BODY_LIMIT:
        raise ValueError('Встроенный Preview поддерживает до 3 МБ файлов. Используйте ZIP для более крупных сайтов.')
    for path in sorted(assets):
        files['assets/' + path.name] = path.read_bytes()
    return [{'file': path, 'data': b64encode(data).decode(), 'encoding': 'base64'}
            for path, data in files.items()]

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

def publish(project, directory, raw):
    token, team, target = credentials(raw, include_project=True)
    files = preview_files(project, directory)
    existing = api_request('GET', '/v9/projects/' + target, token, team)
    name = existing.get('name')
    if existing.get('id') != target or not isinstance(name, str) or not re.fullmatch(r'[a-z0-9_.-]{1,100}', name):
        raise ValueError('Не удалось подтвердить существующий проект Vercel.')
    result = api_request('POST', '/v13/deployments', token, team, {
        'name': name, 'project': target, 'files': files,
        'projectSettings': {'framework': None, 'buildCommand': None, 'installCommand': None,
                            'outputDirectory': None, 'rootDirectory': None},
    })
    return summarize(result), target, team

def refresh(deployment, raw):
    token, _, _ = credentials(raw)
    ident = deployment['id']
    return summarize(api_request('GET', '/v13/deployments/' + ident, token, deployment['team']), ident)
