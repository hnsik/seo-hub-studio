from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.request import urlopen
from zipfile import ZipFile

from app import make_server
import experiment_runtime
from experiment_sites import import_results, prepare, write_package
from experiments import history
from storage import Conflict


class ExperimentSiteTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.server = self.enterContext(make_server(self.root))
        self.store = self.server.store
        a, b = self.store.list()[:2]
        today = datetime.now(UTC).date()
        self.data = dict(start=(today-timedelta(days=1)).isoformat(), end=(today+timedelta(days=1)).isoformat(),
                         a=a, b=b, split=50, metric='click', dimension='layout', minimum=30)

    def bundle(self):
        stream = BytesIO()
        plan = write_package(self.store, self.data, stream)
        with ZipFile(stream) as archive:
            self.assertIsNone(archive.testzip())
            self.assertNotIn('observations.sqlite3', archive.namelist())
            dest = self.root / 'package'
            archive.extractall(dest)
            self.assertEqual(json.loads(archive.read('plan.json'))['plan'], plan)
        self.script = dest / 'experiment_runtime.py'
        with patch.object(experiment_runtime, '__file__', str(self.script)):
            return experiment_runtime.load_site()

    def request(self, site, path='/', cookie='', event=None, **options):
        response = {}

        def start(status, headers):
            response.update(code=int(status[:3]), headers=dict(headers))

        env = dict(PATH_INFO=path, HTTP_COOKIE=cookie, REQUEST_METHOD='GET', HTTP_USER_AGENT='Browser')
        if event is not None:
            env.update(REQUEST_METHOD='POST', HTTP_X_STUDIO_TRIAL=site.plan['trial'],
                       PATH_INFO='/_studio/event', CONTENT_LENGTH=str(len(event)))
            env['wsgi.input'] = BytesIO(event)
        env.update(options)
        response['body'] = b''.join(site(env, start))
        return response

    def test_export_serves_stable_variants_and_standalone_results(self):
        site = self.bundle()
        for group in ('a', 'b'):
            token = next(f'{i:032x}' for i in range(1000) if site.group(f'{i:032x}') == group)
            with patch('experiment_runtime.secrets.token_hex', return_value=token):
                first = self.request(site, **{'wsgi.url_scheme': 'https'})
            self.assertEqual(first['code'], 200)
            self.assertIn(b'/_studio/measure.js', first['body'])
            cookie = first['headers']['Set-Cookie']
            for key in ['HttpOnly', 'SameSite=Lax', 'Secure']:
                self.assertIn(key, cookie)
            cookie = cookie.split(';')[0]
            with patch.object(experiment_runtime, '__file__', str(self.script)):
                again = experiment_runtime.load_site()
            later = self.request(again, '/index.html', cookie, HTTP_USER_AGENT='Search bot')
            self.assertNotIn('Set-Cookie', later['headers'])
            self.assertEqual(first['body'], later['body'])
            self.assertEqual(again.group(again.visitor(cookie)), group)
            self.assertIn(site.plan[group]['name'].encode(), later['body'])
            for goal in (b'1', b'0', b'1'):
                self.assertEqual(self.request(site, cookie=cookie, event=goal)['code'], 204)
            self.assertEqual(site.results()[group], dict(visitors=1, events=1))
        subprocess.run([sys.executable, str(self.script), 'results'], check=True, capture_output=True, timeout=20)
        results = json.loads(self.script.with_name('results.json').read_text())
        self.assertEqual(set(results), {'trial', 'observed', 'a', 'b'})
        self.assertEqual(results['a'], results['b'])
        self.assertNotIn(token, json.dumps(results))
        b = self.data['b']
        self.store.save(b['id'], dict(self.store.get(b['id']), name='Revised B'), b['revision'])
        for _ in range(2):
            with self.store.connect() as db:
                report = import_results(db, self.data['a']['id'], results)
                self.assertEqual(report['b']['name'], b['name'])
                self.assertEqual(report['b']['revision'], b['revision'])
                self.assertEqual(history(db, self.data['a']['id']), [report])
                self.assertEqual(report['status'], 'small')
        with self.assertRaises(Conflict):
            prepare(self.store, self.data)

    def test_invalid_events_period_and_private_files(self):
        site = self.bundle()
        head = self.request(site, REQUEST_METHOD='HEAD')
        self.assertNotIn('Set-Cookie', head['headers'])
        self.assertEqual(head['body'], b'')
        cookie = self.request(site)['headers']['Set-Cookie'].split(';')[0]
        bad = cookie[:-1] + ('0' if cookie[-1] != '0' else '1')
        for params in [dict(cookie=bad), dict(cookie=''), dict(cookie=cookie, HTTP_X_STUDIO_TRIAL='')]:
            self.assertEqual(self.request(site, event=b'1', **params)['code'], 403)
        for data in (b'2', b'', b'00'):
            self.assertEqual(self.request(site, cookie=cookie, event=data)['code'], 400)
        for path in ('plan.json', 'wsgi.py', 'observations.sqlite3', '../plan.json', 'results.json', 'a/index.html'):
            self.assertEqual(self.request(site, '/' + path)['code'], 404)
        for date in ('2020-01-01', '2999-01-01'):
            site.plan.update(start=date, end=date)
            self.assertEqual(self.request(site, cookie=cookie)['body'], site.files['a']['index.html'])
            self.assertEqual(self.request(site, event=b'1', cookie=cookie)['code'], 403)
        self.assertFalse(site.results()['a']['visitors'] + site.results()['b']['visitors'])

    def test_speed_only_first_load_and_guarded_result_import(self):
        self.data.update(metric='fast')
        site = self.bundle()
        cookie = self.request(site)['headers']['Set-Cookie'].split(';')[0]
        for value in (b'0', b'1'):
            self.request(site, cookie=cookie, event=value)
        counts = site.results()
        self.assertEqual(counts[site.group(site.visitor(cookie))], dict(visitors=1, events=0))
        key = self.data['a']['id']
        stats = dict(counts, a=dict(visitors=120, events=10), b=dict(visitors=120, events=90))
        for project, result in [(key, counts), (self.data['b']['id'], stats), (key, dict(stats, trial='other')),
                                (key, dict(stats, observed='2999-01-01T00:00:00Z')),
                                (key, dict(stats, observed='2020-01-01T00:00:00Z')),
                                (key, dict(stats, a=dict(visitors=120, events=121)))]:
            with self.assertRaises(ValueError), self.store.connect() as db:
                import_results(db, project, result)
        with self.store.connect() as db:
            self.assertEqual(history(db, key), [])
            self.assertEqual(import_results(db, key, stats)['status'], 'active')

    def test_local_preview_is_isolated_and_cleanup_follows_server(self):
        preview = self.server.experiment_preview
        with self.assertRaises(ValueError):
            write_package(self.store, dict(self.data, start='2020-01-01', end='2020-02-01'), BytesIO())
        session = preview.start(self.store, self.data)
        folder = Path(preview.temporary.name)
        with self.assertRaises(Conflict):
            preview.start(self.store, self.data)
        with self.assertRaises(Conflict):
            preview.stop('stale')
        with urlopen(session['url'], timeout=5) as response:
            self.assertIn(b'/_studio/measure.js', response.read())
        self.assertEqual(session['plan'], preview.status()['plan'])
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM experiment_plans').fetchone()[0], 0)
        self.server.server_close()
        self.assertIsNone(preview.status())
        self.assertFalse(folder.exists())
