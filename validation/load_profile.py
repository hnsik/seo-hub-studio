"""Offline acceptance exercise for the seven workload scenarios in §72 of FINAL V2.0."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, time
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import ai_content
from app import make_server
from backup import write_asset
import import_queue
import mcp_proposals
import media_library
from presets import presets
import profile_archive
import publishing
from site_audit import check_site
from storage import Conflict

PROJECTS = 100
ASSETS = 1024
PASSES = 10
PREVIEWS = 12


def require(value, message):
    if not value:
        raise RuntimeError(message)


def populate(store):
    templates = presets()
    names = []
    with store.connect() as db:
        for i in range(ASSETS):
            data = BytesIO()
            Image.new('RGB', (16, 16), (i // 256, i % 256, 50)).save(data, format='PNG')
            raw = data.getvalue()
            name = sha256(raw).hexdigest() + '.png'
            write_asset(store.assets, name, raw)
            media_library.update(db, dict(filename=name, title=f'Fixture {i:04}', rights='Synthetic'), store.assets)
            names.append(name)
    require(len(set(names)) == ASSETS, 'Duplicate PNG fixture')
    for i in range(len(store.list()), PROJECTS):
        doc = dict(templates[i % len(templates)], name=f'Site {i}', favicon=names[i])
        store.create(doc)
    ids = [item['id'] for item in store.list()]
    require(len(set(ids)) == PROJECTS, 'Missing projects')
    return ids, names


def check_files(store, project, names):
    with store.connect() as db:
        found = []
        while len(found) < len(names):
            page = media_library.catalog(db, project, store.assets, query='Fixture ', offset=len(found))
            require(page['total'] == ASSETS and page['items'], 'Missing catalog page')
            found.extend(row['filename'] for row in page['items'] if row['rights'] == 'Synthetic')
            require(all(row['rights'] == 'Synthetic' for row in page['items']), 'Rights metadata changed')
        require(found == sorted(names), 'Catalog sort or pagination error')
        unused = media_library.catalog(db, project, store.assets, query='Fixture ', scope='unused')
        require(unused['total'] == ASSETS - (PROJECTS - 3), 'Incorrect unused file count')
        require(media_library.usage(db, names[0], 0)['total'] == 0, 'Unexpected project link')
        report = media_library.usage(db, names[PROJECTS - 1], 0)
        require(report['total'] == 1 and report['items'][0]['places'] == ['Favicon'], 'Favicon owner changed')
        exclusive = media_library.catalog(db, project, store.assets, query='Fixture ', scope='exclusive')
        require(exclusive['total'] == 1, 'Project must have its own favicon')
        require(project['favicon'].encode() in media_library.project_csv(db, project, store.assets),
                'Favicon missing from CSV')
    for name in names:
        require(sha256((store.assets / name).read_bytes()).hexdigest() == name[:-4], 'Corrupt asset')


def fill_queue(store):
    for i in range(import_queue.PENDING_LIMIT):
        html = f'<h1>Import {i}</h1><p>Local HTML fixture {i}</p>'.encode()
        import_queue.enqueue_file(store, f'{i}.html', html, {})
    try:
        import_queue.enqueue_file(store, 'overflow.html', b'<h1>Overflow</h1>', {})
    except ValueError:
        return
    raise RuntimeError('Queue accepted an extra file')


def resume_imports(server):
    queue, store = server.import_queue, server.store
    stop = Event()
    with store.connect() as db:
        previous = [j for j in import_queue.jobs(db) if j['state'] == 'running']
    require(len(previous) == 1, 'Missing interrupted job')
    interrupted = previous[0]['id']
    require(queue.claim() is None, 'A second worker bypassed an active lease')
    # Only change the worker clock for the recovery step, without waiting four minutes.
    with patch('import_queue.time', return_value=time() + import_queue.LEASE_SECONDS + 1):
        require(queue.run_one(stop), 'No work resumed')
    with store.connect() as db:
        require(import_queue.jobs(db, [interrupted])[0]['state'] == 'paused', 'Missing paused job')
    import_queue.control(store, dict(id=interrupted, action='retry'))
    while queue.run_one(stop):
        pass
    with store.connect() as db:
        jobs = import_queue.jobs(db)
    require(len(jobs) == import_queue.PENDING_LIMIT and all(j['state'] == 'completed' for j in jobs),
            'Not all imports completed')
    require(len({j['project'] for j in jobs}) == len(jobs), 'Duplicate imported projects')
    require(all(j['attempts'] == (2 if j['id'] == interrupted else 1) for j in jobs), 'Unexpected retries')


def audit_loop(store, ids, started):
    for _ in range(PASSES):
        for ident in ids:
            doc = store.get(ident)
            result = check_site(doc, store.assets)
            require(result['pages'] == 1 + len(doc.get('pages', [])), 'Incomplete SEO report')
            started.set()


def repeated_previews(store, project):
    credentials = dict(token='synthetic-fixture', target='prj_example', team='team_example')
    for i in range(PREVIEWS):
        responses = [dict(id='prj_example', name='example'),
                     dict(id=f'dpl_load{i}', readyState='QUEUED', url='example.vercel.app')]
        with patch('publishing.api_request', side_effect=responses) as api:
            result, target, team = publishing.publish(project, store.assets, credentials)
            require([c.args[0] for c in api.call_args_list] == ['GET', 'POST'], 'Unexpected deployment requests')
        with store.connect() as db:
            for _ in range(2):
                publishing.record(db, project, result, target, team)


def exercise(server, ids):
    store = server.store
    before = store.get(ids[0])
    proposal = mcp_proposals.request(store, ids[0], before['revision'], 'update_content',
                                     field='title', candidate='Concurrent proposal')
    editing, release, started = Event(), Event(), Event()

    def delayed_response(*args, **kwargs):
        editing.set()
        require(release.wait(30), 'Concurrent edit timed out')
        return 'Delayed generation'

    payload = dict(provider='openai', key='synthetic-fixture', model='test', confirmed=True,
                   operation='rewrite', field='title', max_tokens=200)
    with ThreadPoolExecutor(max_workers=4) as pool, patch('ai_content.generate', side_effect=delayed_response):
        audit = pool.submit(audit_loop, store, ids, started)
        require(started.wait(30), 'Audit did not start')
        imports = pool.submit(resume_imports, server)
        publish = pool.submit(repeated_previews, store, store.get(ids[1]))
        generated = pool.submit(ai_content.make_draft, before, payload)
        generated.add_done_callback(lambda _: editing.set())
        try:
            require(editing.wait(30), 'Offline generator did not start')
            if generated.done():
                generated.result()
                raise RuntimeError('Unexpected synchronous generation')
            saved = store.save(ids[0], dict(before, title='Manual edit'), before['revision'])
        finally:
            release.set()
        draft = generated.result(timeout=30)
        for apply in (lambda: ai_content.apply_draft(store, saved, draft, saved['revision']),
                      lambda: mcp_proposals.review(store, ids[0], proposal['id'], 'apply', before['revision'], True)):
            try:
                apply()
            except Conflict:
                continue
            raise RuntimeError('Stale suggestion overwrote concurrent edit')
        for task in (imports, publish, audit):
            task.result(timeout=300)
    require(store.get(ids[0]) == saved, 'Concurrent edit was lost')
    return proposal['id']


def inspect_profile(store, ids, names, proposal):
    require(len(store.list()) == PROJECTS + import_queue.PENDING_LIMIT, 'Incorrect project count')
    project = store.get(ids[0])
    require(project['title'] == 'Manual edit' and len(store.history(ids[0])) == 1, 'History mismatch')
    with store.connect() as db:
        require(db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', 'SQLite integrity check failed')
        require(len(publishing.list_deployments(db, ids[1])) == PREVIEWS, 'Preview history mismatch')
        require(mcp_proposals.lookup(db, ids[0], proposal)['status'] == 'pending', 'Review decision changed')
        require(all(j['state'] == 'completed' for j in import_queue.jobs(db)), 'Import queue changed')
    for ident in ids:
        require(store.get(ident)['id'] == ident, 'A project is missing')
    check_files(store, project, names)


def run(root):
    started = monotonic()
    profile = root / 'profile'
    with make_server(profile) as server:
        ids, names = populate(server.store)
        fill_queue(server.store)
    # A separate process claims a real job and exits before converting the HTML.
    command = ('from app import make_server; import sys; server=make_server(sys.argv[1]); '
               'job=server.import_queue.claim(); server.server_close(); sys.exit(int(job is None))')
    subprocess.run([sys.executable, '-c', command, str(profile)], cwd=ROOT, check=True, timeout=60)
    with make_server(profile) as server:
        proposal = exercise(server, ids)
        inspect_profile(server.store, ids, names, proposal)
        original = {row['id']: server.store.get(row['id']) for row in server.store.list()}
    archive = root / 'archive.zip'
    profile_archive.write_archive(profile, archive)
    with ZipFile(archive) as bundle:
        require(bundle.testzip() is None, 'Corrupt ZIP')
    with make_server(profile_archive.restore_archive(profile, archive)) as server:
        inspect_profile(server.store, ids, names, proposal)
        require({row['id']: server.store.get(row['id']) for row in server.store.list()} == original,
                'Restored content differs')
    print(f'{PROJECTS} initial projects, {ASSETS} assets, {PASSES * PROJECTS} audits, '
          f'{import_queue.PENDING_LIMIT} imports, {PREVIEWS} simulated previews. '
          f'Checked restart, concurrent editing, stale requests and {len(original)} restored projects. '
          f'{monotonic()-started:.2f}s.')


if __name__ == '__main__':
    with TemporaryDirectory() as path:
        run(Path(path))
