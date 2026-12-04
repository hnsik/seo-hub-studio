from copy import deepcopy
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from app import make_server
import cloudflare_api
import dns_diagnostics
import dns_manager
from storage import Conflict

ZONE = 'example.org'
OWNER = 'www.example.org'
ZONE_ID = 'a' * 32
RECORD_ID = 'b' * 32
NEW_ID = 'c' * 32
TOKEN = 'fixture-credential-sample'
INITIAL = dict(id=RECORD_ID, type='A', name=OWNER, content='192.0.2.11', ttl=60, proxied=False,
               comment='Sample comment', tags=['source:manual'])


class Cloudflare:
    def __init__(self):
        self.records = [deepcopy(INITIAL)]
        self.calls = []
        self.before_write = None
        self.error = None

    def __call__(self, method, path, token, body=None):
        if token != TOKEN:
            raise cloudflare_api.Rejected('Token refused')
        self.calls.append((method, path, body))
        prefix = f'/zones/{ZONE_ID}'
        parts = urlsplit(path)
        records = prefix + '/dns_records'
        if method == 'GET' and parts.path == prefix:
            return dict(id=ZONE_ID, name=ZONE)
        if method == 'GET' and parts.path == records:
            if parse_qs(parts.query).get('name.exact') != [OWNER]:
                raise AssertionError(path)
            return deepcopy(self.records)
        if self.before_write:
            self.before_write()
        if self.error:
            raise self.error
        if method == 'POST' and parts.path == records:
            item = dict(body, id=NEW_ID)
            self.records.append(item)
            return deepcopy(item)
        key = parts.path.removeprefix(records + '/')
        item = next(row for row in self.records if row['id'] == key)
        if method == 'PATCH':
            item.update(body)
            return deepcopy(item)
        if method == 'DELETE':
            self.records.remove(item)
            return {'id': key}
        raise AssertionError((method, path))


class DnsDiagnosticsTests(TestCase):
    def test_resolves_effective_address_and_keeps_absence_distinct_from_errors(self):
        target = 'alias.example.net.'
        alias = {'name': OWNER + '.', 'type': 5, 'TTL': 120, 'data': target}
        address = {'name': target, 'type': 1, 'TTL': 180, 'data': '192.0.2.42'}
        unrelated = {'name': 'unrelated.example.org.', 'type': 1, 'TTL': 60, 'data': '192.0.2.99'}
        text = {'name': target, 'type': 16, 'TTL': 200, 'data': '"v=spf1 -all"'}
        payloads = {
            'A': dict(Status=0, AD=True, Answer=[alias, address, unrelated]),
            'AAAA': dict(Status=2),
            'CNAME': dict(Status=0, Answer=[alias]),
            'TXT': dict(Status=0, Answer=[alias, text]),
            'MX': dict(Status=0, Answer=[alias, {'name': target, 'type': 15, 'TTL': 240, 'data': '0 .'}]),
        }

        def doh(url, allowed, size, **options):
            parts = urlsplit(url)
            request = parse_qs(parts.query)
            kind = request['type'][0]
            self.assertEqual(parts.netloc, 'cloudflare-dns.com')
            self.assertEqual(request['name'], [OWNER])
            self.assertEqual(allowed, {'application/dns-json'})
            self.assertTrue(options['same_origin'])
            return json.dumps(dict(payloads[kind], Question=[
                dict(name=OWNER + '.', type=dns_diagnostics.RECORD_TYPES[kind])])).encode(), url, 'utf-8'

        with patch('dns_diagnostics.fetch_resource', side_effect=doh) as network:
            result = dns_diagnostics.inspect(dict(name=OWNER.upper() + '.', expected_type='CNAME', expected=target))
            missed = dns_diagnostics.inspect(dict(name=OWNER, expected_type='A', expected='192.0.2.99'))
        self.assertEqual(network.call_count, 10)
        self.assertEqual(result['connection'], 'address')
        self.assertEqual(result['comparison'], dict(type='CNAME', expected=target.rstrip('.'), state='match'))
        self.assertEqual(missed['comparison']['state'], 'different')
        by_type = {row['type']: row for row in result['checks']}
        self.assertTrue(by_type['A']['authenticated'])
        self.assertEqual(by_type['AAAA']['state'], 'dns_error')
        self.assertEqual(by_type['MX']['records'][-1]['content'], '0 .')
        self.assertEqual(by_type['TXT']['records'][-1]['content'], '"v=spf1 -all"')

    def test_invalid_name_and_malformed_or_unreachable_dns_answer_are_not_matches(self):
        self.assertEqual(dns_diagnostics.dns_name('_DMARC.пример.рф.'), '_dmarc.xn--e1afmkfd.xn--p1ai')
        for value in ('https://example.org', 'localhost', '1.2.3.4', 'foo..example.org'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                dns_diagnostics.dns_name(value)
        payload = b'{"Status":0,"Question":[{"name":"different.example.org.","type":1}]}'
        with patch('dns_diagnostics.fetch_resource', return_value=(payload, '', 'utf-8')):
            result = dns_diagnostics.public_query(OWNER, 'A')
        self.assertEqual(result['state'], 'unavailable')
        with patch('dns_diagnostics.fetch_resource', side_effect=ValueError('timeout')):
            result = dns_diagnostics.inspect(dict(name=OWNER, expected_type='AAAA', expected='2001:0db8::1'))
        self.assertEqual((result['connection'], result['comparison']['state']), ('unknown', 'unknown'))


class DnsManagerTests(TestCase):
    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())
        self.server = self.enterContext(make_server(self.directory))
        self.store = self.server.store
        self.project = self.store.get(self.store.list()[0]['id'])
        self.provider = Cloudflare()
        self.enterContext(patch('dns_manager.api', side_effect=self.provider))
        self.input = dict(zone_id=ZONE_ID, zone=ZONE, name=OWNER, token=TOKEN, revision=self.project['revision'],
                          operation='edit', record_id=RECORD_ID, type='A', ttl=120, content='192.0.2.42')
        self.clock = 1_800_000_000

    def prepare(self, **options):
        return dns_manager.prepare(self.store, self.project, dict(self.input, **options), now=self.clock)

    def apply(self, plan, **options):
        request = dict(plan=plan['id'], confirmed=True, token=TOKEN)
        return dns_manager.commit(self.store, self.project, dict(request, **options), clock=lambda: self.clock)

    def test_create_edit_delete_save_before_writing_and_never_replay(self):
        def forensic_snapshot():
            with self.store.connect() as db:
                latest = dns_manager.history(db, self.project['id'], self.clock)[0]
                self.assertEqual(latest['state'], 'sending')
                self.assertEqual(latest['before'], self.provider.records)

        self.provider.before_write = forensic_snapshot
        for operation, method in [('edit', 'PATCH'), ('create', 'POST'), ('delete', 'DELETE')]:
            plan = self.prepare(operation=operation, content='192.0.2.42' if operation == 'edit' else '192.0.2.44')
            requests = len(self.provider.calls)
            with self.assertRaises(ValueError):
                self.apply(plan, confirmed=False)
            self.assertEqual(len(self.provider.calls), requests)
            self.assertEqual(self.apply(plan)['state'], 'applied')
            self.assertEqual(self.provider.calls[-1][0], method)
            total = len(self.provider.calls)
            self.assertEqual(self.apply(plan)['state'], 'applied')
            self.assertEqual(len(self.provider.calls), total)
            if operation == 'edit':
                self.assertEqual(self.provider.records[0]['comment'], INITIAL['comment'])
            self.clock += 1
        with make_server(self.directory) as reopened, reopened.store.connect() as db:
            history = dns_manager.history(db, self.project['id'], self.clock)
            self.assertEqual([row['operation'] for row in history], ['delete', 'create', 'edit'])
            self.assertEqual(history[-1]['before'], [INITIAL])
            self.assertNotIn(TOKEN, json.dumps([dict(row) for row in db.execute('SELECT * FROM dns_changes')]))

    def test_rejects_outside_zone_stale_dns_revisions_and_expired_plans(self):
        for overrides in (dict(name='outside.example.net'), dict(revision=999), dict(record_id='a/b')):
            with self.subTest(overrides=overrides), self.assertRaises((ValueError, Conflict)):
                self.prepare(**overrides)
        self.assertEqual(self.provider.calls, [])
        plan = self.prepare()
        self.provider.records[0]['ttl'] = 180
        self.assertEqual(self.apply(plan)['state'], 'conflict')
        self.assertTrue(all(method == 'GET' for method, _, _ in self.provider.calls))
        expired = self.prepare(ttl=300)
        self.clock += dns_manager.PLAN_SECONDS + 1
        with self.assertRaises(Conflict):
            self.apply(expired)
        wrong = self.store.get(self.store.list()[1]['id'])
        with self.assertRaises(KeyError):
            dns_manager.commit(self.store, wrong, dict(plan=expired['id'], confirmed=True, token=TOKEN))

    def test_ambiguous_write_cannot_replay_and_concurrent_confirmation_is_rejected(self):
        first = self.prepare()
        other = self.prepare(ttl=300)

        def try_parallel():
            with self.assertRaises(Conflict):
                self.apply(other)

        self.provider.before_write = try_parallel
        self.provider.error = ValueError('Connection closed')
        self.assertEqual(self.apply(first)['state'], 'unknown')
        with self.assertRaises(Conflict):
            self.apply(first)
        self.assertEqual([method for method, _, _ in self.provider.calls if method != 'GET'], ['PATCH'])

    def test_txt_configuration_formats_plain_values_and_keeps_explicit_chunks(self):
        plain = self.prepare(operation='create', type='TXT', content='v=spf1 -all')
        self.assertEqual(plain['proposal']['content'], '"v=spf1 -all"')
        chunks = self.prepare(operation='create', type='TXT', content='"one" "two"')
        self.assertEqual(chunks['proposal']['content'], '"one" "two"')
        with self.assertRaises(ValueError):
            self.prepare(operation='create', type='TXT', content='"unclosed')
