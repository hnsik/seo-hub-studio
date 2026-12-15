"""Compare FINAL V2.0 and the access table to tools visible through the MCP SDK."""
import asyncio
from collections import defaultdict
from itertools import product
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mcp_server import make_mcp
from storage import Store


def require_equal(actual, expected, description):
    if actual != expected:
        raise SystemExit(f'{description}: missing {sorted(expected - actual)}, unexpected {sorted(actual - expected)}')


def permissions():
    spec = (ROOT / 'SPECIFICATION.md').read_text(encoding='utf8')
    tools, rights = spec.split('## 61.1.', 1)[1].split('## 61.2.', 1)
    required = set(re.findall(r'^- ([a-z_]+)\.', tools, re.M))
    roles = [name.lower().replace(' ', '-') for name in
             re.findall(r'^- ([A-Za-z ]+)\.', rights.split('По умолчанию:', 1)[0], re.M)]
    if len(required) != 39 or len(roles) != 6:
        raise SystemExit('Check sections 61.1 and 61.2 of FINAL V2.0')
    table = defaultdict(set)
    seen = set()
    doc = (ROOT / 'docs/MCP.md').read_text(encoding='utf8')
    for flags, column in re.findall(r'^\| ([^|]+) \| ([^|]+) \|', doc, re.M):
        methods = set(re.findall(r'`([a-z_]+)`', column))
        if not methods:
            continue
        flag = re.search(r'--(?:role )?([a-z-]+)', flags)
        key = flag[1] if flag else 'cancel' if methods == {'cancel_task'} else 'read-only'
        if seen & methods:
            raise SystemExit(f'Duplicated in MCP.md: {sorted(seen & methods)}')
        table[key].update(methods)
        seen.update(methods)
    require_equal(seen, required, 'MCP.md vs section 61.1')
    require_equal(set(table), set(roles) | {'allow-expenses', 'allow-screenshots', 'cancel'}, 'MCP.md vs section 61.2')
    return roles, table


async def verify(store):
    roles, table = permissions()
    optional = [mode for mode in roles if mode != 'read-only']
    base = table['read-only'] | {'get_block', 'list_content_proposals'}
    readonly = base | table['research'] | table['allow-expenses'] | {'get_import_status'}
    project = store.list()[0]['id']
    count = 0
    for switches in product((False, True), repeat=len(optional) + 2):
        *mask, expenses, screenshots = switches
        active = {role for role, enabled in zip(optional, mask, strict=True) if enabled}
        expected = base.union(*(table[role] for role in active))
        if 'content-editor' in active:
            expected.add('propose_content_change')
        if expenses:
            expected.update(table['allow-expenses'])
        if screenshots:
            expected.update(table['allow-screenshots'])
        if screenshots or active - {'research'}:
            expected.update(table['cancel'])
        server = make_mcp(store, [project], roles=active or ['read-only'], allow_expenses=expenses,
                          dataset='test-dataset' if 'research' in active else None, screenshots=screenshots)
        tools = await server.list_tools()
        description = f'{sorted(active)}, expenses={expenses}, screenshots={screenshots}'
        require_equal({tool.name for tool in tools}, expected, description)
        require_equal({t.name for t in tools if t.annotations and t.annotations.readOnlyHint},
                      expected & readonly, f'Read-only annotations for {description}')
        count += 1
    require_equal({t.name for t in await make_mcp(store).list_tools()}, base, 'Default permissions')
    legacy = make_mcp(store, [project], allow_proposals=True)
    require_equal({t.name for t in await legacy.list_tools()}, base | {'propose_content_change', 'cancel_task'},
                  'Legacy --allow-proposals')
    print(f'39 tools, 6 roles, {count} scoped configurations, default and legacy permissions verified.')


if __name__ == '__main__':
    with TemporaryDirectory() as directory:
        asyncio.run(verify(Store(directory)))
