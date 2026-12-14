"""Standalone WSGI A/B site. This file is also bundled with exported experiments."""
from contextlib import closing
from datetime import UTC, datetime, time
from email.utils import format_datetime
from hashlib import sha256
import hmac
from http.cookies import CookieError, SimpleCookie
import json
import mimetypes
from pathlib import Path
import re
import secrets
import sqlite3
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server


class Experiment:
    def __init__(self, plan, files, database):
        self.plan = plan
        self.files = files
        self.database = database
        self.cookie = 'studio_ab_' + plan['trial']
        self.local_host = None
        with closing(sqlite3.connect(database)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS settings (trial TEXT PRIMARY KEY, secret BLOB NOT NULL)')
            db.execute('''CREATE TABLE IF NOT EXISTS visits (
                trial TEXT NOT NULL, visitor BLOB NOT NULL, variant TEXT NOT NULL, goal INTEGER NOT NULL,
                PRIMARY KEY (trial, visitor))''')
            db.execute('INSERT OR IGNORE INTO settings VALUES (?,?)', (plan['trial'], secrets.token_bytes(32)))
            self.secret = db.execute('SELECT secret FROM settings WHERE trial=?', (plan['trial'],)).fetchone()[0]

    def signature(self, token):
        return hmac.digest(self.secret, token.encode('ascii'), 'sha256').hex()

    def visitor(self, cookie):
        jar = SimpleCookie()
        try:
            jar.load(cookie)
        except CookieError:
            return None
        if self.cookie not in jar:
            return None
        value = jar[self.cookie].value
        if not re.fullmatch(r'[a-f0-9]{32}\.[a-f0-9]{64}', value):
            return None
        token, signature = value.split('.')
        return token if hmac.compare_digest(signature, self.signature(token)) else None

    def group(self, token):
        # Assignment is independent of URL, referrer, user agent and device.
        bucket = int.from_bytes(hmac.digest(self.secret, b'group:' + token.encode(), 'sha256')[:8], 'big')
        return 'a' if bucket * 100 < self.plan['split'] * 2**64 else 'b'

    def observe(self, token, goal):
        visitor = sha256(token.encode()).digest()
        query = 'INSERT INTO visits VALUES (?,?,?,?) ON CONFLICT(trial,visitor) '
        if self.plan['metric'] == 'fast':
            query += 'DO NOTHING'
        else:
            query += 'DO UPDATE SET goal=MAX(goal,excluded.goal)'
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute(query, (self.plan['trial'], visitor, self.group(token), goal))

    def results(self):
        counts = {key: dict(visitors=0, events=0) for key in ('a', 'b')}
        with closing(sqlite3.connect(self.database)) as db:
            for variant, visitors, events in db.execute(
                    'SELECT variant,COUNT(*),SUM(goal) FROM visits WHERE trial=? GROUP BY variant',
                    (self.plan['trial'],)):
                counts[variant] = dict(visitors=visitors, events=events)
        return dict(trial=self.plan['trial'], observed=datetime.now(UTC).isoformat(), **counts)

    def __call__(self, env, start_response):
        headers = [('Cache-Control', 'private, no-store'), ('Vary', 'Cookie'),
                   ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'strict-origin-when-cross-origin')]

        def respond(status, body=b'', media='text/plain; charset=utf-8'):
            response = headers + [('Content-Type', media)]
            if status != '204 No Content':
                response.append(('Content-Length', str(len(body))))
            start_response(status, response)
            return [] if env['REQUEST_METHOD'] == 'HEAD' or not body else [body]

        if self.local_host and env.get('HTTP_HOST') != self.local_host:
            return respond('403 Forbidden')
        now = datetime.now(UTC)
        active = self.plan['start'] <= now.date().isoformat() <= self.plan['end']
        path = env.get('PATH_INFO', '/').removeprefix('/') or 'index.html'
        method = env['REQUEST_METHOD']
        token = self.visitor(env.get('HTTP_COOKIE', '')) if active else None
        if method == 'POST' and path == '_studio/event':
            # Custom headers require a same-origin request. The site grants no CORS permissions.
            if not token or env.get('HTTP_X_STUDIO_TRIAL') != self.plan['trial']:
                return respond('403 Forbidden')
            if env.get('CONTENT_LENGTH') != '1':
                return respond('400 Bad Request')
            value = env['wsgi.input'].read(1)
            if value not in (b'0', b'1'):
                return respond('400 Bad Request')
            self.observe(token, int(value))
            return respond('204 No Content')
        if method not in ('GET', 'HEAD'):
            return respond('405 Method Not Allowed')
        if path == '_studio/measure.js':
            return respond('200 OK', self.files['script'], 'text/javascript; charset=utf-8')
        document = path.endswith('.html') and path != '404.html' and path in self.files['a']
        if active and document and not token and method == 'GET':
            token = secrets.token_hex(16)
            expires = datetime.combine(datetime.fromisoformat(self.plan['end']).date(), time.max, UTC)
            secure = '; Secure' if env.get('wsgi.url_scheme') == 'https' else ''
            headers.append(('Set-Cookie', f'{self.cookie}={token}.{self.signature(token)}; Path=/; '
                            f'Expires={format_datetime(expires, usegmt=True)}; HttpOnly; SameSite=Lax{secure}'))
        files = self.files[self.group(token) if token else 'a']
        # The manifest is the only file namespace exposed to HTTP.
        if path not in files:
            return respond('404 Not Found', files['404.html'], 'text/html; charset=utf-8')
        body = files[path]
        if isinstance(body, Path):
            body = body.read_bytes()
        if document and token:
            tag = (f'<script defer src="/_studio/measure.js" data-trial="{self.plan["trial"]}" '
                   f'data-metric="{self.plan["metric"]}"></script>')
            body = body.replace(b'</head>', tag.encode() + b'</head>', 1)
        types = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
                 '.css': 'text/css; charset=utf-8', '.avif': 'image/avif', '.woff2': 'font/woff2',
                 '.webp': 'image/webp', '.svg': 'image/svg+xml'}
        media = types.get(Path(path).suffix) or mimetypes.guess_type(path)[0] or 'application/octet-stream'
        return respond('200 OK', body, media)


class QuietHandler(WSGIRequestHandler):
    timeout = 10

    def log_message(self, *args):
        pass


class LocalServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def local_server(site, port=0):
    server = make_server('127.0.0.1', port, site, server_class=LocalServer, handler_class=QuietHandler)
    site.local_host = f'127.0.0.1:{server.server_port}'
    return server


def load_site():
    root = Path(__file__).resolve().parent
    manifest = json.loads((root / 'plan.json').read_text(encoding='utf-8'))
    files = {'script': (root / 'measure.js').read_bytes()}
    for key in ('a', 'b'):
        files[key] = {}
        for name in manifest['files'][key]:
            path = root / key / name
            if not path.resolve().is_relative_to(root / key):
                raise ValueError('Invalid site path')
            files[key][name] = path.read_bytes() if name.endswith('.html') else path
    return Experiment(manifest['plan'], files, root / 'observations.sqlite3')


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['serve', 'results'])
    parser.add_argument('--port', type=int, default=8080)
    options = parser.parse_args()
    site = load_site()
    if options.command == 'results':
        destination = Path(__file__).resolve().with_name('results.json')
        destination.write_text(json.dumps(site.results(), indent=2), encoding='utf-8')
        print(destination)
    else:
        with local_server(site, options.port) as server:
            print(f'http://{site.local_host}/', flush=True)
            server.serve_forever()
