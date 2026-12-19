"""Availability of local export resources and explicitly selected public links."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4
import json
import re
from urllib.parse import urldefrag, urlsplit

from bulk_styles import selected_projects
from importer import fetch_resource
from link_manager import locations
from render import asset_path, block_media_names, external, page_logo_asset, project_assets
from storage import Conflict
from resource_integrity import ResourceCheck
from site_fonts import font_names
from site_audit import local_destination_exists, rendered_pages

NETWORK_BATCH = 20
FINDING_LIMIT = 40
HISTORY_LIMIT = 10


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS link_check_reports(
        id INTEGER PRIMARY KEY, project_id TEXT NOT NULL, body TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS link_check_sessions(
        token TEXT PRIMARY KEY, created TEXT NOT NULL, body TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS link_check_history ON link_check_reports(project_id,id DESC)')


def public_status(url):
    chain = []
    try:
        fetch_resource(url, None, 0, time_limit=5, status_chain=chain)
    except ValueError as error:
        return dict(status='unknown', chain=chain, message=str(error))
    code = chain[-1]
    if code in (404, 410):
        return dict(status='broken', chain=chain)
    if 200 <= code < 300:
        return dict(status='redirected' if len(chain) > 1 else 'ok', chain=chain)
    return dict(status='unknown', chain=chain)


def inventory(project, directory, resources=None):
    resources = resources or ResourceCheck(directory)
    pages = rendered_pages(project, directory)
    authored = defaultdict(set)
    for page, _, _, _, url in locations(project):
        if re.fullmatch(r'(?:[a-z0-9-]+\.html|#[a-zA-Z0-9_-]+)', url):
            name = page['slug'] + '.html' if page.get('slug') else 'index.html'
            authored[name].add(url)
    records = []
    for name, (_, page, markup) in pages.items():
        targets = sorted(set(markup.links) | authored[name])
        for target in targets:
            if external(target):
                records.append(dict(page=name, target=target, kind='external'))
            else:
                address = urlsplit(target)
                if not (address.scheme or address.netloc):
                    status = 'ok' if local_destination_exists(name, address, pages) else 'broken'
                    records.append(dict(page=name, target=target, kind='internal', status=status))
        files = {filename for item in page['blocks'] for filename in block_media_names(item)}
        if project.get('favicon'):
            files.add(project['favicon'])
        files.update(project.get('favicon_sizes', {}).values())
        files.update(font_names(project))
        if logo := page_logo_asset(project, page):
            files.add(logo)
        if page.get('social_image'):
            files.add(page['social_image'])
        for filename in sorted(files):
            records.append(dict(page=name, target=filename, kind='media', **resources.check(filename)))
    return records, len(pages)


def summarize(project, records, page_count, statuses, checked_at):
    counts = Counter()
    kinds = Counter()
    findings = []
    for row in records:
        kind = row['kind']
        kinds[kind] += 1
        if kind == 'external':
            row = dict(row, **statuses.get(urldefrag(row['target']).url, {'status': 'skipped'}))
        counts[row['status']] += 1
        if row['status'] in {'broken', 'unknown', 'redirected'}:
            findings.append(row)
    priorities = {'broken': 0, 'unknown': 1, 'redirected': 2}
    findings.sort(key=lambda row: priorities[row['status']])
    return dict(id=project['id'], name=project['name'], revision=project['revision'], checked_at=checked_at,
                pages=page_count, counts=dict(counts), kinds=dict(kinds),
                findings=findings[:FINDING_LIMIT], finding_count=len(findings))


def media_stamp(directory, projects):
    """Bind cached results to the exact projects and file versions, including absent files."""
    stamp = sha256()
    names = set()
    for site in projects.values():
        assets = project_assets(site)
        names.update(assets)
        stamp.update(json.dumps([site['id'], site['revision'], sorted(assets)]).encode())
    for name in sorted(names):
        try:
            path = asset_path(name, directory)
            if directory.is_symlink() or (directory / name).is_symlink() or path and path.is_symlink():
                details = 'symlink'
            elif path is None:
                details = 'absent'
            else:
                stat = path.stat()
                details = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        except OSError:
            details = 'unavailable'
        stamp.update(json.dumps([name, details]).encode())
    return stamp.hexdigest()


def read_session(store, token):
    if not isinstance(token, str) or not re.fullmatch('[a-f0-9]{32}', token):
        raise ValueError('Некорректное продолжение проверки.')
    with store.connect() as db:
        row = db.execute('SELECT body FROM link_check_sessions WHERE token=? AND created>=?',
                         (token, (datetime.now(UTC) - timedelta(days=1)).isoformat())).fetchone()
    if not row:
        raise Conflict('Проверка уже продолжена или устарела. Запустите её заново.')
    return json.loads(row['body'])


def run(store, data):
    include_external = data.get('external', False)
    offset = data.get('offset', 0)
    if type(include_external) is not bool or type(offset) is not int or offset < 0 or (offset and not include_external):
        raise ValueError('Проверьте параметры запуска проверки ссылок.')
    token = data.get('resume')
    if token is not None and (include_external or offset):
        raise ValueError('Продолжение проверки файлов не выполняет сетевых запросов.')
    session = read_session(store, token) if token is not None else None
    projects = selected_projects(store, data.get('projects'))
    stamp = media_stamp(store.assets, projects)
    if session and session['stamp'] != stamp:
        raise Conflict('Состав проектов или файлы изменились. Начните проверку заново.')
    resources = ResourceCheck(store.assets)
    if session:
        resources.checked.update(session['checked'])
    inventories = [(project, *inventory(project, store.assets, resources)) for project in projects.values()]
    targets = list(dict.fromkeys(urldefrag(row['target']).url for _, rows, _ in inventories
                                 for row in rows if row['kind'] == 'external'))
    if offset and offset >= len(targets):
        raise ValueError('Для выбранного пакета больше нет внешних ссылок.')
    statuses = session['statuses'] if session else {}
    if session:
        offset = session['offset']
        include_external = session['external']
    if include_external and targets and not session:
        batch = targets[offset:offset + NETWORK_BATCH]
        with ThreadPoolExecutor(max_workers=4) as worker:
            statuses = dict(zip(batch, worker.map(public_status, batch), strict=True))
    checked_at = datetime.now(UTC).isoformat()
    reports = [summarize(project, rows, count, statuses, checked_at) for project, rows, count in inventories]
    deferred = {name for name, result in resources.checked.items() if result.get('deferred')}
    continuation = uuid4().hex if deferred else None
    if continuation or session:
        progress = dict(total=len(resources.checked), remaining=len(deferred), resume=continuation,
                        single=len(projects) == 1)
        for report in reports:
            report['resources'] = progress
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for site in projects.values():
            row = db.execute('SELECT revision FROM projects WHERE id=?', (site['id'],)).fetchone()
            if not row or row['revision'] != site['revision']:
                raise Conflict('Проект изменился во время проверки. Начните заново.')
        if (continuation or session) and media_stamp(store.assets, projects) != stamp:
            raise Conflict('Файлы изменились во время проверки. Начните заново.')
        if session and not db.execute('DELETE FROM link_check_sessions WHERE token=?', (token,)).rowcount:
            raise Conflict('Проверка уже продолжена в другом окне.')
        if continuation:
            snapshot = dict(stamp=stamp, checked={name: value for name, value in resources.checked.items()
                                                 if name not in deferred},
                            statuses=statuses, external=include_external, offset=offset)
            db.execute('INSERT INTO link_check_sessions VALUES (?,?,?)',
                       (continuation, checked_at, json.dumps(snapshot)))
        db.execute('''DELETE FROM link_check_sessions WHERE created<? OR token NOT IN
                      (SELECT token FROM link_check_sessions ORDER BY created DESC LIMIT 10)''',
                   ((datetime.now(UTC) - timedelta(days=1)).isoformat(),))
        for report in reports:
            ident = report['id']
            db.execute('INSERT INTO link_check_reports(project_id,body) VALUES (?,?)',
                       (ident, json.dumps(report, ensure_ascii=False)))
            db.execute('''DELETE FROM link_check_reports WHERE project_id=? AND id NOT IN (
                SELECT id FROM link_check_reports WHERE project_id=? ORDER BY id DESC LIMIT ?
            )''', (ident, ident, HISTORY_LIMIT))
    cursor = offset + len(statuses)
    return dict(projects=reports, resume=continuation, external_offset=offset, external_count=len(targets), external_checked=len(statuses),
                next_offset=cursor if include_external and cursor < len(targets) else None)


def history(db, ident):
    reports = [json.loads(row['body']) for row in db.execute(
        'SELECT body FROM link_check_reports WHERE project_id=? ORDER BY id DESC LIMIT ?', (ident, HISTORY_LIMIT))]
    for report in reports:
        progress = report.get('resources')
        if progress and progress['resume'] and not db.execute(
                'SELECT 1 FROM link_check_sessions WHERE token=? AND created>=?',
                (progress['resume'], (datetime.now(UTC) - timedelta(days=1)).isoformat())).fetchone():
            progress['resume'] = None
    return reports
