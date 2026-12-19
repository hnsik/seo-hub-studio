import asyncio
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from mcp_proposals import create_tables, propose, review
from storage import Conflict, Store

ROOT = Path(__file__).resolve().parents[1]

class MCPTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = directory.name
        self.store = Store(self.root)
        with self.store.connect() as db:
            create_tables(db)
        self.items = self.store.list()
        self.project = self.store.get(self.items[0]['id'])

    def test_real_stdio_session_with_project_scope(self):
        async def check(allow):
            args = [str(ROOT / 'mcp_server.py'), '--data', self.root, '--project', self.project['id']]
            if allow:
                args.extend(['--allow-proposals','--allow-expenses'])
            params = StdioServerParameters(command=sys.executable, args=args, cwd=str(ROOT))
            async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
                await session.initialize()
                tools = {item.name for item in (await session.list_tools()).tools}
                self.assertIn('run_seo_audit', tools)
                self.assertEqual('propose_content_change' in tools, allow)
                self.assertEqual('get_expenses' in tools, allow)
                extra = ['get_site_structure','list_blocks','run_mobile_audit','get_audit_results','analyze_competitors']
                if allow:
                    extra.append('get_expenses')
                for name in extra:
                    self.assertIn(name, tools)
                    reply = await session.call_tool(name, {'project_id': self.project['id']})
                    self.assertFalse(reply.isError, str(reply.content))
                    denied = await session.call_tool(name, {'project_id': self.items[1]['id']})
                    self.assertTrue(denied.isError)
                result = await session.call_tool('list_projects', {})
                self.assertFalse(result.isError, str(result.content))
                self.assertEqual((result.structuredContent or json.loads(result.content[0].text))['total'], 1)
                outside = await session.call_tool('get_project', {'project_id': self.items[1]['id']})
                self.assertTrue(outside.isError)
                if allow:
                    response = await session.call_tool('propose_content_change', {
                        'project_id': self.project['id'], 'revision': self.project['revision'],
                        'field': 'title', 'candidate': 'Suggested through MCP'
                    })
                    self.assertFalse(response.isError, str(response.content))
                    self.assertEqual((response.structuredContent or json.loads(response.content[0].text))['status'], 'pending')
                    self.assertEqual(self.store.get(self.project['id'])['title'], self.project['title'])
                check = await session.call_tool('run_seo_audit', {'project_id': self.project['id']})
                self.assertFalse(check.isError)
        asyncio.run(check(False))
        asyncio.run(check(True))

    def test_review_is_atomic_and_records_one_revision(self):
        project = self.project
        first = propose(self.store, project['id'], project['revision'], 'title', 'Suggested title')
        duplicate = propose(self.store, project['id'], project['revision'], 'title', 'Suggested title')
        self.assertEqual(first['id'], duplicate['id'])
        result = review(self.store, project['id'], first['id'], 'apply', project['revision'])
        self.assertEqual(result['proposal']['status'], 'applied')
        self.assertEqual(result['project']['title'], 'Suggested title')
        self.assertEqual(len(self.store.history(project['id'])), 1)
        with self.assertRaises(Conflict):
            review(self.store, project['id'], first['id'], 'apply', project['revision'])

    def test_manual_changes_invalidates_proposal(self):
        project = self.project
        proposal = propose(self.store, project['id'], project['revision'], 'title', 'Suggested title')
        saved = self.store.save(project['id'], dict(project, title='Manual title'), project['revision'])
        with self.assertRaises(Conflict):
            review(self.store, project['id'], proposal['id'], 'apply', saved['revision'])
        result = review(self.store, project['id'], proposal['id'], 'reject', saved['revision'])
        self.assertEqual(result['proposal']['status'], 'rejected')
        self.assertEqual(self.store.get(project['id'])['title'], 'Manual title')
