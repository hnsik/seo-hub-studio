import asyncio
from base64 import b32decode
from http.client import HTTPConnection
import json
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase
from unittest.mock import patch

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import access_gateway as gateway
from app import make_server
import research
import studio_agent


class GatewayTests(TestCase):
    def setUp(self):
        self.folder = self.enterContext(TemporaryDirectory())
        self.editor = self.enterContext(make_server(self.folder))
        self.store = self.editor.store
        self.gateway = self.editor.gateway
        self.first,self.second,*_ = self.store.list()

    def start(self, **kw):
        options = dict(channels=['mobile'],projects=[self.first['id']],confirmed=True)
        self.grant = self.gateway.start(dict(options,**kw))
        self.port = self.grant['port']
        self.host = '127.0.0.1:'+str(self.port)
        self.origin = 'http://'+self.host
        return self.grant

    def request(self, path, data=None, credential='', **headers):
        hdrs = {'Host':self.host}
        if data is not None:
            hdrs.update({'Origin':self.origin,'X-Studio-Mobile':'1','Content-Type':'application/json'})
        if credential:
            hdrs['Authorization']='Bearer '+credential
        hdrs.update(headers)
        connection = HTTPConnection(self.host,timeout=5)
        try:
            connection.request('GET' if data is None else 'POST',path,
                               json.dumps(data).encode() if data is not None else None,hdrs)
            response = connection.getresponse()
            raw = response.read()
            self.assertEqual(response.getheader('Cache-Control'),'no-store')
            return response.status,json.loads(raw) if raw and 'application/json' in response.getheader('Content-Type') else raw
        finally:
            connection.close()

    def login(self):
        code = gateway.otp(b32decode(self.grant['seed']),int(time()//30)) if self.grant['seed'] else ''
        code,body = self.request('/login',dict(key=self.grant['pair'],otp=code))
        self.assertEqual(code,200,body)
        self.assertEqual([p['id'] for p in body['projects']],[self.first['id']])
        return body['session']

    def panel(self, key, action='dashboard', **options):
        return self.request('/panel',dict(dict(project=self.first['id'], action=action),**options),key)

    def test_disabled_confirmation_loopback_stop_restart(self):
        self.assertFalse(self.gateway.status()['active'])
        for args in [dict(confirmed=False),dict(port=22),dict(port=65536),dict(projects=[]),
                     dict(permissions=['deploy']),dict(channels=['ssh']),dict(permissions=['approve'])]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.start(**args)
        data=self.start()
        self.assertEqual(self.gateway.server.server_address,('127.0.0.1',data['port']))
        self.assertTrue(self.gateway.status(True)['connected'])
        with self.assertRaises(ValueError):
            self.start()
        self.assertEqual(self.request('/api/library')[0],404)
        self.assertEqual(self.request('/api/access/start',{})[0],404)
        self.assertEqual(self.request('/health',Host='remote.invalid')[0],403)
        self.assertEqual(self.request('/login',dict(key=data['pair']),Origin='https://other.example')[0],403)
        self.assertEqual(self.request('/login',dict(key=data['pair']),**{'X-Studio-Mobile':''})[0],403)
        self.gateway.close()
        self.assertFalse(self.gateway.status()['active'])
        with self.assertRaises(OSError):
            self.request('/health')
        with make_server(self.folder) as other:
            status=other.gateway.status()
            self.assertFalse(status['active'])
            self.assertEqual(status['events'][0]['event'],'stop')

    def test_short_lived_pairing_no_replay_disjoint_credentials_and_idle(self):
        data=self.start(channels=['mcp','mobile'],two_factor=True)
        self.assertEqual(self.request('/login',dict(key=data['pair']))[0],401)
        session=self.login()
        self.assertEqual(self.request('/login',dict(key=data['pair']))[0],401)
        self.assertEqual(self.panel(data['key'])[0],401)
        self.assertEqual(self.request('/mcp',dict(jsonrpc='2.0',id=1,method='ping'),session)[0],401)
        self.assertEqual(self.panel(session)[0],200)
        self.gateway.server.grant.last -= gateway.IDLE+1
        self.assertEqual(self.panel(session)[0],401)
        status=self.gateway.status()
        self.assertFalse(status['paired'])
        for secret in [session,data['key'],data['pair'],data['seed']]:
            self.assertNotIn(secret,json.dumps(status))
            self.assertNotIn(secret.encode(),self.store.database.read_bytes())

    def test_otp_standard_vector_and_pairing_expiration(self):
        self.assertEqual(gateway.otp(b'12345678901234567890',1),'287082')
        self.start()
        self.gateway.server.grant.start -= gateway.PAIRING + 1
        self.assertEqual(self.request('/login',dict(key=self.grant['pair']))[0],401)
        self.gateway.server.grant.start -= gateway.LIFETIME
        self.assertFalse(self.gateway.status()['active'])

    def test_rate_limits_and_logout(self):
        self.start()
        session=self.login()
        self.assertEqual(self.panel(session,'logout')[0],200)
        for i in range(8):
            self.assertEqual(self.panel(session)[0],401)
        self.assertEqual(self.panel(session)[0],429)

    def test_scope_readonly_and_research_opt_in(self):
        self.start()
        session = self.login()
        code,data = self.panel(session)
        self.assertEqual(code,200)
        self.assertEqual(set(data),{'project','get_deployment_status'})
        self.assertEqual(self.panel(session,project=self.second['id'])[0],401)
        for op in ('run_mobile_audit','run_seo_audit','preview','decide','publish','get_expenses'):
            self.assertEqual(self.panel(session,op)[0],401)
        self.gateway.close()
        with self.store.connect() as db:
            study = research.save_dataset(db,'Selected', [dict(query='map',country='UK',volume=6)])
            research.save_dataset(db,'Excluded', [dict(query='private',country='RU',volume=123)])
        self.start(permissions=['analytics','cost','audit','preview'],dataset=study['id'])
        session = self.login()
        code,data = self.panel(session)
        self.assertEqual(code,200)
        self.assertIn('get_expenses',data)
        self.assertIn('get_positions',data)
        self.assertEqual(data['get_research_results']['name'],'Selected')
        self.assertNotIn('Excluded',json.dumps(data))
        self.assertEqual(self.panel(session,'run_seo_audit')[0],200)
        self.assertEqual(self.panel(session,'run_mobile_audit')[0],200)
        with patch('mimetypes.guess_type',return_value=(None,None)):
            html=self.panel(session,'preview')[1]['html']
        self.assertIn('Content-Security-Policy',html)
        self.assertIn('data:image/webp',html)
        self.assertEqual(self.panel(session,'preview',page='../')[0],400)

    def test_mobile_can_decide_only_scoped_pending_agent_edits(self):
        def proposal(ref,tools):
            job=studio_agent.plan(self.store,dict(projects=[ref],allowed=tools,content={'title':'Reviewed'}))
            return studio_agent.step(self.store,'run',dict(id=job['id']))['id']
        first=proposal(self.first,['content'])
        another=proposal(self.second,['content'])
        copy=proposal(self.first,['duplicate'])
        self.start(permissions=['approve'],two_factor=True)
        session=self.login()
        rows=self.panel(session)[1]['pending']
        self.assertEqual([item['id'] for item in rows],[first])
        args=dict(revision=self.first['revision'],decision='apply',confirmed=True)
        for other in [another,copy]:
            self.assertEqual(self.panel(session,'decide',plan=other,**args)[0],409)
        self.assertEqual(self.panel(session,'decide',plan=first,**dict(args,confirmed=False))[0],400)
        self.assertEqual(self.panel(session,'decide',plan=first,**args)[0],200)
        self.assertEqual(self.panel(session,'decide',plan=first,**args)[0],409)
        self.assertEqual(self.store.get(self.first['id'])['title'],'Reviewed')
        self.assertEqual(self.store.get(self.second['id'])['revision'],self.second['revision'])

    def test_real_sdk_streamable_http_and_filtered_read_scope(self):
        grant=self.start(channels=['mcp'],permissions=['audit'])
        self.assertEqual(self.request('/')[0],404)
        self.assertEqual(self.request('/mcp',{})[0],401)
        self.assertEqual(self.request('/mcp')[0],405)

        async def check():
            headers={'Authorization':'Bearer '+grant['key']}
            async with httpx.AsyncClient(headers=headers,trust_env=False) as client:
                async with streamable_http_client(self.origin+'/mcp',http_client=client) as (reader,writer,_):
                    async with ClientSession(reader,writer) as session:
                        await session.initialize()
                        tools={tool.name for tool in (await session.list_tools()).tools}
                        self.assertIn('run_mobile_audit',tools)
                        self.assertNotIn('get_expenses',tools)
                        self.assertNotIn('propose_content_change',tools)
                        result=await session.call_tool('list_projects',{})
                        self.assertEqual(json.loads(result.content[0].text)[0]['id'],self.first['id'])
                        seo=await session.call_tool('run_seo_audit',dict(project_id=self.first['id']))
                        self.assertIn('findings',json.loads(seo.content[0].text))
        asyncio.run(check())
        for name,ref in [('get_expenses',self.first),('run_seo_audit',self.second),('publish',self.first)]:
            payload=dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name=name,arguments=dict(project_id=ref['id'])))
            self.assertEqual(self.request('/mcp',payload,grant['key'])[1]['error']['code'],-32602)
        self.assertTrue(any(r['event']=='run_seo_audit' for r in self.gateway.status()['events']))

    def test_timed_out_service_and_offline_only_audits(self):
        self.start(permissions=['audit'])
        session=self.login()
        with patch('ai_content.HTTPSConnection') as provider:
            self.assertEqual(self.panel(session,'run_mobile_audit')[0],200)
            provider.assert_not_called()
        self.gateway.server.grant.start -= gateway.LIFETIME + 5
        self.assertEqual(self.panel(session)[0],401)
