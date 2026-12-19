"""Local inventory and read-only batch operations for explicitly selected sites."""
from datetime import date
from io import BytesIO
import json
import re
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZipFile
from pathlib import Path

from analytics import latest_daily, number
from bulk_styles import selected_projects
from render import asset_path, audit, canonical, mobile_audit, site_files
from site_audit import check_site

PAGE_SIZE = 25
BATCH_LIMIT = 64 * 1024 * 1024
SORT = {'name', 'updated', 'language', 'domain', 'status'}


def publish_status(db, ident):
    production = db.execute("""SELECT status FROM publications
        WHERE studio_id=? AND mode='production' AND status='READY' LIMIT 1""", (ident,)).fetchone()
    if production:
        return 'published', 'Vercel'
    production = db.execute("""SELECT 1 FROM cf_production_operations
        WHERE studio_id=? AND stage='active' LIMIT 1""", (ident,)).fetchone()
    if production:
        return 'published', 'Cloudflare Pages'
    recent = db.execute("""SELECT status,'Vercel' AS host,created FROM (
        SELECT status,created FROM publications WHERE studio_id=? ORDER BY created DESC LIMIT 1
    ) UNION ALL SELECT status,'Cloudflare Pages',created FROM (
        SELECT CASE WHEN mode='production' AND status='SUCCESS' THEN 'verify-active' ELSE status END AS status,
               created FROM cf_deployments WHERE studio_id=? ORDER BY created DESC LIMIT 1
    ) UNION ALL SELECT build,'GitHub Pages',created FROM (
        SELECT build,created FROM github_page_jobs WHERE studio_id=? AND stage='committed'
        ORDER BY created DESC LIMIT 1
    ) UNION ALL SELECT stage,'SFTP / VPS',created FROM (
        SELECT stage,created FROM sftp_publications WHERE project_id=? AND stage!='prepared'
        ORDER BY created DESC LIMIT 1
    ) ORDER BY created DESC LIMIT 1""", (ident, ident, ident, ident)).fetchone()
    if not recent:
        return 'draft', ''
    if recent['status'] in {'READY', 'SUCCESS'}:
        return 'preview', recent['host']
    if recent['status'] in {'built', 'published'}:
        return 'published', recent['host']
    if recent['status'] in {'ERROR', 'FAILURE', 'CANCELED', 'DELETED', 'SKIPPED', 'errored', 'failed', 'conflict'}:
        return 'issue', recent['host']
    return 'pending', recent['host']


def observed(db, ident):
    indexed = db.execute('SELECT body FROM index_reports WHERE project_id=? ORDER BY created DESC,rowid DESC LIMIT 1',
                         (ident,)).fetchone()
    health = db.execute('SELECT body FROM health_reports WHERE project_id=? ORDER BY created DESC,rowid DESC LIMIT 1',
                        (ident,)).fetchone()
    inspection = json.loads(indexed['body']) if indexed else {}
    diagnostics = json.loads(health['body']) if health else {}
    return {
        'google': inspection.get('report', {}).get('verdict', ''),
        'google_date': inspection.get('created', ''),
        'issues': (len(diagnostics.get('findings', [])) + int(bool(diagnostics.get('error')))
                   if diagnostics else None),
        'health_date': diagnostics.get('created', ''),
    }


def available_metrics(db, ident, month):
    totals = [dict(row) for row in db.execute("""SELECT currency,
        sum(CASE WHEN kind='cost' THEN amount ELSE 0 END) AS costs,
        sum(CASE WHEN kind='revenue' THEN amount ELSE 0 END) AS revenue
        FROM finance_entries WHERE project=? AND day LIKE ? AND kind IN ('cost','revenue')
        GROUP BY currency ORDER BY currency""", (ident, month + '-%'))]
    report = latest_daily(db, ident)
    if report is None:
        row = db.execute("SELECT body FROM analytics_reports WHERE project_id=? AND provider='google'", (ident,)).fetchone()
        report = json.loads(row['body']) if row else {}
    search = None
    if report.get('dimension') == 'date' and report.get('rows'):
        dates = [entry['key'] for entry in report['rows']]
        clicks = [number(entry.get('clicks')) for entry in report['rows']]
        if len(dates) == len(set(dates)) and all(value is not None for value in clicks):
            search = {'clicks': sum(clicks), 'start': min(dates), 'end': max(dates), 'days': len(dates)}
    return dict(finance=totals, search=search)


def matches(project, org, options):
    needle = options.get('query', '').strip().casefold()
    if needle and needle not in ' '.join((project['name'], project['base'], org.get('topic', ''),
                                         org.get('folder', ''), org.get('group', ''),
                                         *org.get('tags', []))).casefold():
        return False
    if any(options.get(key) and org.get(key, '').casefold() != options[key].strip().casefold()
           for key in ('folder', 'group', 'geo', 'topic')):
        return False
    return (not options.get('language') or project['lang'].casefold() == options['language'].strip().casefold())


def inventory(db, directory, options):
    offset = options.get('offset', 0)
    sort = options.get('sort', 'updated')
    flag = options.get('visibility', 'active')
    chosen_status = options.get('status', '')
    filters = ('query', 'folder', 'group', 'geo', 'language', 'host', 'project', 'topic')
    if (type(offset) is not int or not 0 <= offset <= 1_000_000 or sort not in SORT
        or flag not in ('active', 'archived', 'favorites', 'all')
        or chosen_status not in ('', 'draft', 'published', 'preview', 'pending', 'issue')
        or any(not isinstance(options.get(key, ''), str) or len(options.get(key, '')) > 300 for key in filters)):
        raise ValueError('Проверьте фильтры центра сайтов.')
    rows = []
    for row in db.execute('SELECT id,revision,updated,body FROM projects'):
        if options.get('project') and row['id'] != options['project']:
            continue
        project = json.loads(row['body'])
        org = project.get('organization', {})
        archived = bool(org.get('archived'))
        if ((flag in ('active', 'favorites') and archived) or (flag == 'archived' and not archived)
            or (flag == 'favorites' and not org.get('favorite')) or not matches(project, org, options)):
            continue
        status, host = publish_status(db, row['id'])
        if (chosen_status and status != chosen_status) or (options.get('host') and host != options['host']):
            continue
        base = canonical(project)
        thumbnail = next((block['image'] for block in project['blocks'] if block['image']
                         and not block['image'].endswith('.mp4') and asset_path(block['image'], directory)), '')
        rows.append(dict(id=row['id'], name=project['name'], revision=row['revision'], updated=row['updated'],
                         organization=org, language=project['lang'], status=status, hosting=host,
                         domain=urlsplit(base).hostname or '', thumbnail=thumbnail, pages=1 + len(project.get('pages', [])),
                         **observed(db, row['id'])))
    rows.sort(key=lambda row: (row[sort].casefold(), row['name'].casefold(), row['id']), reverse=sort == 'updated')
    summary = dict(projects=len(rows), published=sum(row['status'] == 'published' for row in rows),
                   drafts=sum(row['status'] == 'draft' for row in rows),
                   domains=len({row['domain'] for row in rows if row['domain']}),
                   attention=sum(bool(row['issues']) or row['status'] == 'issue' for row in rows))
    return rows, summary


def listing(db, directory, options):
    rows, summary = inventory(db, directory, options)
    month = options.get('month') or date.today().strftime('%Y-%m')
    if not isinstance(month, str) or not re.fullmatch(r'[0-9]{4}-(?:0[1-9]|1[0-2])', month):
        raise ValueError('Укажите месяц отчёта.')
    offset = options.get('offset', 0)
    page = [dict(row, **available_metrics(db, row['id'], month)) for row in rows[offset:offset + PAGE_SIZE]]
    return dict(total=len(rows), summary=summary, projects=page, month=month)


def organize(store, data):
    project = store.get(data.get('id'))
    if not isinstance(data.get('organization'), dict):
        raise ValueError('Укажите параметры проекта.')
    return store.save(project['id'], dict(project, organization=data['organization']),
                      data.get('revision'), 'organization_changed')


def audit_project(project, directory):
    report = check_site(project, directory)
    slugs = ['', *(page['slug'] for page in project.get('pages', []))]
    counts = {}
    for label, check in (('seo', audit), ('mobile', mobile_audit)):
        results = [passed for slug in slugs for _, passed in check(project, directory, slug)]
        counts[label] = {'passed': sum(results), 'total': len(results)}
    return dict(name=project['name'], pages=report['pages'], total=report['total'],
                findings=report['findings'][:30], **counts)


def audit_batch(store, selected):
    return [audit_project(project, store.assets) for project in selected_projects(store, selected).values()]


def export_batch(store, selected):
    output = BytesIO()
    total = 0
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        for project in selected_projects(store, selected).values():
            slug = re.sub(r'[^a-z0-9]+', '-', project['name'].lower()).strip('-')[:45] or 'site'
            prefix = f'{slug}-{project["id"][:12]}/'
            files = site_files(project, store.assets)
            for name, value in files.items():
                total += value.stat().st_size if isinstance(value, Path) else len(value)
                if total > BATCH_LIMIT:
                    raise ValueError('Пакет превышает 64 МиБ. Выберите меньше сайтов.')
                if isinstance(value, Path):
                    archive.write(value, prefix + name)
                else:
                    archive.writestr(prefix + name, value)
    return output.getvalue()
