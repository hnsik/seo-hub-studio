"""Inspect an explicitly selected public DNS name through Cloudflare DoH."""
from concurrent.futures import ThreadPoolExecutor
from ipaddress import ip_address
import json
import re
from urllib.parse import urlencode

from domain_expiration import normalize_domain
from importer import fetch_resource

RECORD_TYPES = {'A': 1, 'AAAA': 28, 'CNAME': 5, 'TXT': 16, 'MX': 15}
TYPE_BY_NUMBER = {number: name for name, number in RECORD_TYPES.items()}
DOH = 'https://cloudflare-dns.com/dns-query'
DNS_LABEL = re.compile(r'[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?')


def dns_name(value):
    if not isinstance(value, str) or not 0 < len(value) <= 254:
        raise ValueError('Укажите имя DNS без протокола и пути.')
    labels = value.strip().removesuffix('.').split('.')
    if len(labels) < 2:
        raise ValueError('Укажите полное имя DNS.')
    result = []
    for position, label in enumerate(labels):
        if label == '*' and position == 0:
            result.append(label)
            continue
        normalized = normalize_domain(label + '.example').split('.')[0] if not label.isascii() else label.lower()
        if not DNS_LABEL.fullmatch(normalized):
            raise ValueError('Недопустимая метка в имени DNS.')
        result.append(normalized)
    name = '.'.join(result)
    if len(name) > 253 or result[-1].isdigit() or '_' in result[-1]:
        raise ValueError('Укажите имя DNS без IP-адреса.')
    return name


def record_content(kind, value):
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise ValueError('Укажите значение DNS-записи длиной до 4096 символов.')
    if kind in ('A', 'AAAA'):
        try:
            address = ip_address(value.strip())
        except ValueError as exc:
            raise ValueError('Укажите корректный IP-адрес для ' + kind + '.') from exc
        if address.version != (4 if kind == 'A' else 6) or getattr(address, 'scope_id', None) is not None:
            raise ValueError('Версия IP-адреса не соответствует типу ' + kind + '.')
        return str(address)
    if kind in ('CNAME', 'MX'):
        if kind == 'MX' and value.strip() == '.':
            return '.'
        name = dns_name(value)
        if name.startswith('*.'):
            raise ValueError('Целевое имя не может содержать подстановочный знак.')
        return name
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError('Управляющие символы в TXT не поддерживаются.')
    return value


def dns_answer(row):
    if not isinstance(row, dict) or type(row.get('type')) is not int:
        return None
    kind = TYPE_BY_NUMBER.get(row['type'])
    ttl = row.get('TTL')
    if kind is None or type(ttl) is not int or not 0 <= ttl <= 2**31-1:
        return None
    try:
        owner = dns_name(row.get('name'))
        content = row.get('data')
        if kind == 'MX' and isinstance(content, str):
            priority, target = content.split(maxsplit=1)
            priority = int(priority)
            if not 0 <= priority <= 65535:
                return None
            content = str(priority) + ' ' + record_content(kind, target)
        else:
            content = record_content(kind, content)
    except ValueError:
        return None
    return dict(name=owner, type=kind, ttl=ttl, content=content)


def public_query(name, kind):
    query = urlencode({'name': name, 'type': kind})
    base = dict(type=kind, code=None, authenticated=False, records=[])
    try:
        payload, _, _ = fetch_resource(DOH + '?' + query, {'application/dns-json'}, 128_000,
                                       time_limit=7, same_origin=True)
        result = json.loads(payload)
    except ValueError:
        return dict(base, state='unavailable')
    if not isinstance(result, dict) or type(result.get('Status')) is not int:
        return dict(base, state='unavailable')
    question = result.get('Question')
    try:
        matches = (isinstance(question, list) and len(question) == 1
                   and isinstance(question[0], dict) and dns_name(question[0].get('name')) == name
                   and question[0].get('type') == RECORD_TYPES[kind])
    except ValueError:
        matches = False
    if not matches:
        return dict(base, state='unavailable')
    code = result['Status']
    if result.get('TC') is True:
        return dict(base, state='truncated', code=code)
    if code != 0:
        return dict(base, state='not_found' if code == 3 else 'dns_error',
                    code=code, authenticated=result.get('AD') is True)
    answers = result.get('Answer', [])
    if not isinstance(answers, list) or len(answers) > 128:
        return dict(base, state='unavailable')
    rows = [item for answer in answers if (item := dns_answer(answer)) is not None]
    edges = {row['name']: row['content'] for row in rows if row['type'] == 'CNAME'}
    names = {name}
    cursor = name
    while cursor in edges and edges[cursor] not in names:
        cursor = edges[cursor]
        names.add(cursor)
    relevant = [row for row in rows if row['name'] in names and row['type'] in (kind, 'CNAME')]
    return dict(base, state='ok', code=code, authenticated=result.get('AD') is True, records=relevant)


def inspect(raw):
    name = dns_name(raw.get('name'))
    target_kind = raw.get('expected_type', '')
    if target_kind not in ('', 'A', 'AAAA', 'CNAME'):
        raise ValueError('Выберите A, AAAA или CNAME для проверки подключения.')
    expected = record_content(target_kind, raw.get('expected')) if target_kind else ''
    with ThreadPoolExecutor(max_workers=len(RECORD_TYPES)) as worker:
        lookups = {kind: worker.submit(public_query, name, kind) for kind in RECORD_TYPES}
        checks = {kind: future.result() for kind, future in lookups.items()}
    connected = any(row['type'] == kind for kind in ('A', 'AAAA') for row in checks[kind]['records'])
    addressed = all(checks[kind]['state'] in ('ok', 'not_found') for kind in ('A', 'AAAA'))
    comparison = None
    if target_kind:
        evidence = checks[target_kind]
        matches = any(row['type'] == target_kind and row['content'] == expected
                      and (target_kind != 'CNAME' or row['name'] == name) for row in evidence['records'])
        verdict = ('match' if matches else 'different') if evidence['state'] in ('ok', 'not_found') else 'unknown'
        comparison = dict(type=target_kind, expected=expected, state=verdict)
    connection = 'address' if connected else 'no_address' if addressed else 'unknown'
    return dict(name=name, checks=list(checks.values()), connection=connection, comparison=comparison)
