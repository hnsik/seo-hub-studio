"""Run only the public section 16 list in a disposable, verified installation."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

origin = os.environ['STUDIO_TEST_ORIGIN']


def api(route, data=None):
    request = Request(origin + '/api/' + route, data=json.dumps(data).encode() if data is not None else None,
                      headers={'Origin': origin, 'X-Studio': '1', 'Content-Type': 'application/json'})
    with urlopen(request, timeout=100) as response:
        return response.read() if response.headers.get_content_type() == 'image/png' else json.load(response)


text = Path('requirements/SPECIFICATION.md').read_text(encoding='utf-8')
urls = re.findall(r'^\d+\. (https://\S+)\s*$', text, re.M)
assert len(urls) == len(set(urls)) == 17
project = api('library')['projects'][0]
ident = project['id']
original = api('project/' + ident)
group = api('competitors/create', dict(id=ident, revision=project['revision'], urls=urls, width=390))
assert [item['url'] for item in group['rows']] == urls
assert all(item['state'] == 'pending' for item in group['rows'])
request = dict(id=ident, study=group['id'])
pictures = {}
successes = 0
for index, address in enumerate(urls):
    group = api('competitors/step', dict(request, url=address))
    item = group['rows'][index]
    assert item['state'] in ('ok', 'error') and item['url'] == address
    history = api('competitors/timeline', dict(id=ident, url=address))
    assert len(history) == 1 and history[0]['status'] == item.get('status')
    if item['state'] == 'ok':
        successes += 1
        assert item['status'] == 200
        report = api('competitors/detail', dict(id=ident, snapshot=item['snapshot']))
        assert report['input'] == 'url' and report['revision'] == project['revision']
        assert report['requested'] == address and report['public']['words'] == item['words']
        assert not report['has_previous']
        if item['screenshot']:
            route = 'competitors/image/' + item['snapshot'] + '?id=' + ident
            data = api(route)
            assert data.startswith(b'\x89PNG\r\n\x1a\n') and int.from_bytes(data[16:20], 'big') == 390
            pictures[route] = sha256(data).digest()
    else:
        assert history[0]['id'] is None
    print('Study URL', urlsplit(address).hostname,
          *[item.get(key) for key in ('state','status','download_ms','words','internal','external','images','missing_alt','screenshot')],
          flush=True)
    if index == 7:
        group = api('competitors/load', request)
        assert all(row['state'] == 'pending' for row in group['rows'][8:])
assert api('competitors/load', request) == group
assert api('competitors/step', dict(request, url=urls[0])) == group
assert len(api('competitors/references', dict(id=ident))) == successes
for route, digest in pictures.items():
    assert sha256(api(route)).digest() == digest
assert api('project/' + ident) == original
print(f'Installed live study: {successes}/17 reports, {len(pictures)} PNGs, {17-successes} failed URLs, all outcomes retained.')
assert successes and len(pictures) == successes
