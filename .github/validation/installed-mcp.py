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
    invoked = set()
    async def call(method, **options):
        if method not in ('get_connection_status', 'list_projects', 'list_templates'):
            options['project_id'] = project
        result = await session.call_tool(method, options)
        assert not result.isError, str(result.content)[:300]
        invoked.add(method)
        if result.structuredContent is not None:
            return result.structuredContent
        if method in {'list_templates', 'list_versions', 'list_blocks', 'get_site_structure',
                      'analyze_competitors', 'run_seo_audit', 'run_mobile_audit', 'get_analytics',
                      'get_deployment_status'}:
            return result.content
        return json.loads(result.content[0].text)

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


    # Reconnect with explicit permission to the disposable copy, never to the entire profile.
    origin = os.environ['STUDIO_TEST_ORIGIN']
    request = Request(origin + '/api/research/import?name=RoleQA',
        headers={'Origin': origin, 'X-Studio': '1', 'Content-Type': 'text/csv'},
        data=b'country,language,engine,query,source,date,volume\nGB,en,google,museum,test,2026-11-30,5')
    with urlopen(request, timeout=10) as response:
        dataset = json.load(response)
    project = saved['id']
    params.args = [*prefix, '--data', profile, '--project', project, '--role', 'content-editor',
                   '--role', 'project-manager', '--role', 'design-editor', '--role', 'deployment-request',
                   '--role', 'research', '--dataset', dataset['id'], '--allow-expenses']
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
        await session.initialize()
        assert (await call('list_projects'))['total'] == 1
        assert (await call('get_connection_status'))['research']
        for method in ('list_templates', 'get_site_structure', 'list_blocks', 'analyze_competitors',
                       'run_seo_audit', 'run_mobile_audit', 'get_audit_results', 'get_analytics',
                       'get_deployment_status', 'get_expenses', 'get_logs'):
            await call(method)
        assert 'Content-Security-Policy' in (await call('get_project_preview'))['html']
        for method in ('get_research_results', 'run_geo_research'):
            assert (await call(method, country='GB'))['total'] == 1
        copy = await call('get_project')
        hero = copy['blocks'][1]['id']
        request = await call('update_content', revision=copy['revision'], field='title', candidate='Reviewed title')
        editor('mcp/review', dict(id=project, revision=copy['revision'], proposal=request['task_id'],
                                  confirmed=True, decision='apply'))
        revision = (await call('get_project'))['revision']
        assert revision == copy['revision'] + 1
        await call('list_versions')
        operations = {
            'create_project': dict(name='Studio'),
            'create_from_template': dict(template='Editorial', name='Studio example'),
            'import_website': dict(name='Museum', html='<h1>Museum</h1><p>City museum</p>'),
            'update_block': dict(block_id=hero, profile='mobile', changes={'padding': 44}),
            'move_block': dict(block_id=hero, index=3),
            'remove_block': dict(block_id=hero),
            'update_theme': dict(accent='#4321de'),
            'generate_content': dict(goal='Prepare a draft'),
            'localize_project': dict(language='en', name='English', new_slug='english'),
            'build_site': {}, 'create_backup': {}, 'request_deployment': dict(provider='github')
        }
        for method, options in operations.items():
            task = await call(method, revision=revision, **options)
            assert task['status'] == 'pending'
            if method == 'import_website':
                assert (await call('get_import_status', task_id=task['task_id']))['status'] == 'pending'
            assert (await call('cancel_task', task_id=task['task_id']))['status'] == 'cancelled'
        rollback = await call('request_rollback', revision=revision, version=copy['revision'])
        editor('mcp/review', dict(id=project, revision=revision, proposal=rollback['task_id'],
                                  confirmed=True, destructive=True, decision='apply'))
        restored = await call('get_project')
        assert restored['title'] == copy['title'] and restored['revision'] == revision + 1
        assert editor('project/' + source['id'])['revision'] == source['revision']
        assert len(invoked) == 39, sorted(invoked)
        print('Installed MCP called all 39 tools successfully, verified approval, history and rollback on a copy.')


if __name__ == '__main__':
    asyncio.run(asyncio.wait_for(exercise(*sys.argv[1:]), timeout=185))
