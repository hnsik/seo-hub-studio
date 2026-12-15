"""Verify the installed stdio binary against a running, disposable desktop profile."""
import asyncio
from base64 import b64decode
import json
import os
from pathlib import Path
import struct
import sys
from urllib.request import Request, urlopen

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def editor(path, data=None):
    origin = os.environ['STUDIO_TEST_ORIGIN']
    req = Request(origin + '/api/' + path, headers={'Origin': origin, 'X-Studio': '1',
                  'Content-Type': 'application/json'}, data=json.dumps(data).encode() if data else None)
    with urlopen(req, timeout=15) as response:
        return json.load(response)


async def exercise(profile, command, *prefix):
    projects = editor('library')['projects']
    source = next(p for p in projects if p['name'] == 'Aviamasters')
    project = source['id']
    other = next(p['id'] for p in projects if p['id'] != project)
    env = {k: os.environ[k] for k in ('STUDIO_CAPTURE_CHROMIUM', 'ProgramFiles', 'ProgramFiles(x86)',
                                     'LOCALAPPDATA') if k in os.environ}
    if 'ProgramFiles' in env:
        chrome = Path(env['ProgramFiles']) / 'Google/Chrome/Application/chrome.exe'
        if chrome.is_file():
            env['STUDIO_CAPTURE_CHROMIUM'] = str(chrome)
    params = StdioServerParameters(command=command, env=env, args=[
        *prefix, '--data', profile, '--project', project, '--role', 'design-editor',
        '--role', 'project-manager', '--allow-screenshots'])
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
        await session.initialize()
        tools = {t.name for t in (await session.list_tools()).tools}
        assert {'duplicate_project', 'update_block', 'get_project_screenshot', 'cancel_task'} <= tools
        assert not tools.intersection({'get_expenses', 'update_content', 'request_deployment'})
        result = await session.call_tool('get_project', {'project_id': other})
        assert result.isError

        async def call(method, **options):
            result = await session.call_tool(method, dict(project_id=project, **options))
            assert not result.isError, str(result.content)[:300]
            return result.structuredContent or json.loads(result.content[0].text)

        revision = (await call('get_project'))['revision']
        proposal = await call('add_block', revision=revision, kind='text', title='Cancelled proposal')
        cancelled = await call('cancel_task', task_id=proposal['task_id'])
        assert cancelled['status'] == 'cancelled'
        proposal = await call('duplicate_project', revision=revision, name='Studio MCP QA')
        task = proposal['task_id']
        assert (await call('get_task_status', task_id=task))['status'] == 'pending'
        assert not any(p['name'] == 'Studio MCP QA' for p in editor('library')['projects'])
        saved = editor('mcp/review', dict(id=project, revision=revision, proposal=task,
                       confirmed=True, decision='apply'))['project']
        assert saved['name'] == 'Studio MCP QA' and saved['id'] != project
        assert editor('project/' + saved['id'])['name'] == saved['name']
        assert (await call('get_task_status', task_id=task))['status'] == 'applied'
        assert (await session.call_tool('get_project', dict(project_id=saved['id']))).isError
        assert (await call('get_project'))['revision'] == revision
        print('Installed MCP isolated two roles, rejected other projects, cancelled a request and reopened a reviewed copy.')
        for tool, size in [('get_mobile_screenshot', (390, 844)), ('get_project_screenshot', (1366, 900))]:
            shot = await call(tool)
            async with asyncio.timeout(65):
                while True:
                    status = await call('get_task_status', task_id=shot['task_id'])
                    if status['status'] not in ('running', 'queued'):
                        break
                    await asyncio.sleep(.25)
            assert status['status'] == 'ready', status.get('error')
            png = b64decode(status['data'], validate=True)
            assert png[:8] == b'\x89PNG\r\n\x1a\n' and struct.unpack('>II', png[16:24]) == size
            print(f'Installed MCP verified {tool} PNG {size[0]}x{size[1]}, {len(png)} bytes.')


if __name__ == '__main__':
    asyncio.run(asyncio.wait_for(exercise(*sys.argv[1:]), timeout=185))
