"""Read-only diagnostics for the local MCP process and known public API endpoints."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import json
from pathlib import Path
import os
from socket import gaierror
from ssl import SSLError
import sys
from time import perf_counter

from importer import fetch_resource

ENDPOINTS = {
    'github': ('GitHub API', 'https://api.github.com/meta'),
    'vercel': ('Vercel API', 'https://api.vercel.com/v2/user'),
    'cloudflare': ('Cloudflare API', 'https://api.cloudflare.com/client/v4/user/tokens/verify'),
    'google': ('Google Search Console', 'https://www.googleapis.com/webmasters/v3/sites'),
    'yandex': ('Яндекс Вебмастер', 'https://api.webmaster.yandex.net/v4/user'),
    'openai': ('OpenAI', 'https://api.openai.com/v1/models'),
    'gemini': ('Gemini', 'https://generativelanguage.googleapis.com/v1beta/models'),
    'anthropic': ('Anthropic', 'https://api.anthropic.com/v1/models'),
}
TARGETS = {'mcp': 'Локальный MCP', **{name: label for name, (label, _) in ENDPOINTS.items()}}
LIMIT = 20


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS connection_diagnostics(
        id INTEGER PRIMARY KEY, project_id TEXT NOT NULL, observed TEXT NOT NULL, body TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS diagnostics_by_project ON connection_diagnostics(project_id,id DESC)')


def probe_https(target):
    _, url = ENDPOINTS[target]
    start = perf_counter()
    observation = {}
    try:
        fetch_resource(url, None, 0, time_limit=8, same_origin=True, observation=observation)
    except ValueError as exc:
        cause = exc.__cause__
        if isinstance(cause, SSLError):
            state = 'tls_error'
        elif isinstance(cause, gaierror):
            state = 'dns_error'
        elif isinstance(cause, TimeoutError):
            state = 'timeout'
        elif observation.get('status') in (301, 302, 303, 307, 308):
            state = 'redirect'
        else:
            state = 'unavailable'
    else:
        status = observation.get('status')
        if type(status) is not int:
            state = 'unexpected'
        elif 200 <= status < 300:
            state = 'reachable'
        elif status in (401, 403):
            state = 'restricted'
        elif status == 429:
            state = 'rate_limit'
        else:
            state = 'http_error'
    return dict(target=target, state=state, http=observation.get('status'),
                milliseconds=round((perf_counter() - start) * 1000))


def mcp_command(store, studio):
    if getattr(sys, 'frozen', False):
        child = Path(sys.executable).with_name('SEOHubStudio-MCP.exe')
        command, args = str(child), []
    else:
        child = Path(__file__).resolve().with_name('mcp_server.py')
        command, args = sys.executable, [str(child)]
    if not child.is_file():
        raise FileNotFoundError
    args.extend(['--data', str(store.root.resolve()), '--project', studio])
    return command, args, str(child.parent)


def tool_object(reply):
    if reply.isError:
        return {}
    if isinstance(reply.structuredContent, dict):
        return reply.structuredContent
    if len(reply.content) == 1:
        value = getattr(reply.content[0], 'text', None)
        if isinstance(value, str) and len(value) <= 16_000:
            try:
                decoded = json.loads(value)
            except ValueError:
                return {}
            if isinstance(decoded, dict):
                return decoded
    return {}


async def mcp_session(command, args, cwd, studio):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=command, args=args, cwd=cwd)
    with open(os.devnull, 'w', encoding='utf-8') as log:
        async with asyncio.timeout(20):
            async with stdio_client(params, errlog=log) as (reader, writer), ClientSession(reader, writer) as session:
                initialized = await session.initialize()
                mode = await session.call_tool('get_connection_status', {})
                projects = await session.call_tool('list_projects', {})
                status, selection = tool_object(mode), tool_object(projects)
                items = selection.get('items')
                if (mode.isError or projects.isError or status.get('transport') != 'stdio'
                        or status.get('scope') != 'selected-projects' or status.get('permissions') != 'read_only'
                        or selection.get('total') != 1 or not isinstance(items, list) or len(items) != 1
                        or not isinstance(items[0], dict) or items[0].get('id') != studio):
                    return dict(state='unexpected')
                return dict(state='connected', protocol=initialized.protocolVersion, scope='selected-projects')


def probe_mcp(store, studio):
    start = perf_counter()
    try:
        output = asyncio.run(mcp_session(*mcp_command(store, studio), studio))
    except (FileNotFoundError, ImportError):
        output = dict(state='missing')
    except TimeoutError:
        output = dict(state='timeout')
    except Exception:
        output = dict(state='unavailable')
    return dict(output, target='mcp', milliseconds=round((perf_counter() - start) * 1000))


def run(store, project, raw):
    targets = raw.get('targets')
    if (not isinstance(targets, list) or not 1 <= len(targets) <= len(TARGETS)
            or any(not isinstance(target, str) or target not in TARGETS for target in targets)):
        raise ValueError('Выберите подключения для проверки.')
    unique = list(dict.fromkeys(targets))
    observed = datetime.now(UTC).isoformat()

    def probe(target):
        return probe_mcp(store, project) if target == 'mcp' else probe_https(target)

    with ThreadPoolExecutor(max_workers=4) as worker:
        results = list(worker.map(probe, unique))
    report = dict(observed=observed, checks=results)
    with store.connect() as db:
        db.execute('INSERT INTO connection_diagnostics(project_id,observed,body) VALUES (?,?,?)',
                   (project, observed, json.dumps(report, ensure_ascii=False)))
        db.execute('''DELETE FROM connection_diagnostics WHERE project_id=? AND id NOT IN (
            SELECT id FROM connection_diagnostics WHERE project_id=? ORDER BY observed DESC,id DESC LIMIT ?)''',
                   (project, project, LIMIT))
    return report


def history(db, project):
    return [json.loads(row['body']) for row in db.execute('''SELECT body FROM connection_diagnostics
        WHERE project_id=? ORDER BY observed DESC,id DESC LIMIT ?''', (project, LIMIT))]


def latest(db, names):
    places = ','.join('?' for _ in names)
    rows = db.execute(f'''SELECT project_id, observed, check_result FROM (
        SELECT project_id,observed,json_each.value AS check_result,
            row_number() OVER(PARTITION BY project_id,json_extract(json_each.value,'$.target')
                              ORDER BY observed DESC,connection_diagnostics.id DESC) AS rank
        FROM connection_diagnostics, json_each(body,'$.checks') WHERE project_id IN ({places})
    ) WHERE rank=1 ORDER BY observed DESC,project_id,check_result''', tuple(names))
    result = []
    for row in rows:
        check = json.loads(row['check_result'])
        result.append(dict(check, label=TARGETS[check['target']], project=names[row['project_id']], observed=row['observed']))
    return result
