"""Availability of local export resources and explicitly selected public links."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import json
import re
from urllib.parse import urldefrag, urlsplit

from bulk_styles import selected_projects
from importer import fetch_resource
from link_manager import locations
from render import block_media_names, external, page_logo_asset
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


def run(store, data):
    include_external = data.get('external', False)
    offset = data.get('offset', 0)
    if type(include_external) is not bool or type(offset) is not int or offset < 0 or (offset and not include_external):
        raise ValueError('Проверьте параметры запуска проверки ссылок.')
    projects = selected_projects(store, data.get('projects'))
    resources = ResourceCheck(store.assets)
    inventories = [(project, *inventory(project, store.assets, resources)) for project in projects.values()]
    targets = list(dict.fromkeys(urldefrag(row['target']).url for _, rows, _ in inventories
                                 for row in rows if row['kind'] == 'external'))
    if offset and offset >= len(targets):
        raise ValueError('Для выбранного пакета больше нет внешних ссылок.')
    statuses = {}
    if include_external and targets:
        batch = targets[offset:offset + NETWORK_BATCH]
        with ThreadPoolExecutor(max_workers=4) as worker:
            statuses = dict(zip(batch, worker.map(public_status, batch), strict=True))
    checked_at = datetime.now(UTC).isoformat()
    reports = [summarize(project, rows, count, statuses, checked_at) for project, rows, count in inventories]
    with store.connect() as db:
        for report in reports:
            ident = report['id']
            db.execute('INSERT INTO link_check_reports(project_id,body) VALUES (?,?)',
                       (ident, json.dumps(report, ensure_ascii=False)))
            db.execute('''DELETE FROM link_check_reports WHERE project_id=? AND id NOT IN (
                SELECT id FROM link_check_reports WHERE project_id=? ORDER BY id DESC LIMIT ?
            )''', (ident, ident, HISTORY_LIMIT))
    cursor = offset + len(statuses)
    return dict(projects=reports, external_count=len(targets), external_checked=len(statuses),
                next_offset=cursor if include_external and cursor < len(targets) else None)


def history(db, ident):
    return [json.loads(row['body']) for row in db.execute(
        'SELECT body FROM link_check_reports WHERE project_id=? ORDER BY id DESC LIMIT ?', (ident, HISTORY_LIMIT))]
