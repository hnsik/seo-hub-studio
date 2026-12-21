"""Offline checks for the performance panel, browser errors and isolated execution."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import make_server
from performance_audit import measure, run


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify(root):
    with make_server(root) as server:
        store = server.store
        for item, width in zip(store.list(), [390, 768, 1366], strict=True):
            site = store.get(item['id'])
            row = run(store, dict(id=site['id'], revision=site['revision'], action='lab', width=width))['history'][0]
            require(row['source'] == 'lab' and row['width'] == width and row['inp'] is None, 'Wrong source')
            require(row['loaded'] > 0 and row['duration'] >= row['loaded'] + 1499, 'Truncated measurement')
            require(not (row['exceptions'] or row['rejections'] or row['brokenScripts']), 'Starter script failure')
            require(store.get(site['id']) == site, 'Measurement edited a project')
            print(site['name'], width, 'FCP', row['fcp'], 'LCP', row['lcp'], 'CLS', row['cls'], flush=True)
    files = {'index.html': (b'<!doctype html><h1>Fixture</h1>'
                            b'<script>throw Error("inline")</script>'
                            b'<script src="unknown.js"></script><script src="site-order.js"></script>'),
             'site-order.js': b'Promise.reject(Error("rejection")); throw Error("uncaught")',
             'unknown.js': b'throw Error("unapproved script")'}
    lab = measure(files, 'index.html', 390)
    require((lab['exceptions'], lab['rejections'], lab['brokenScripts']) == (1, 1, 1),
            'Expected one exception, one rejected promise and one unavailable script')
    require('uncaught' not in str(lab), 'Exception text should not be collected')
    print('Synthetic script failures counted separately. Inline and unlisted scripts did not execute.')


if __name__ == '__main__':
    with TemporaryDirectory() as root:
        verify(root)
