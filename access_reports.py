"""Project-scoped, offline reports for the phone and read-only MCP transport."""
from base64 import b64encode
from datetime import UTC, datetime
import json
import mimetypes

import cloudflare_pages
import finance
import github_pages
import publishing
import rank_tracker
from render import WEB, asset_path, mobile_audit, render
import sftp_publish
from site_audit import check_site
from storage import Conflict
import studio_agent


def structure(project):
    pages = [project, *project.get('pages', [])]
    return dict(id=project['id'], revision=project['revision'], name=project['name'],
                pages=[dict(name=p['name'], slug=p.get('slug',''), lang=p['lang'], blocks=len(p['blocks']))
                       for p in pages])


def deployments(db, ident):
    sources = [('Vercel', publishing.list_deployments(db, ident), 'status'),
               ('Cloudflare Pages', cloudflare_pages.history(db, ident), 'status'),
               ('GitHub Pages', github_pages.history(db, ident), 'stage'),
               ('SFTP', sftp_publish.history(db, ident), 'stage')]
    return [dict(provider=name, status=item.get(field) or item.get('state'), revision=item.get('revision'),
                 created=item.get('created')) for name, rows, field in sources for item in rows[:5]]


def positions(db, ident):
    items = rank_tracker.series_list(db, ident, 0)
    series = []
    for row in items['series']:
        points = rank_tracker.latest_positions(db, row['id'])
        series.append(dict(query=row['query'], engine=row['engine'], geo=row['geo'], device=row['device'],
                           dates=[dict(p) for p in points]))
    return dict(total=items['total'], series=series)


def preview(project, directory, slug):
    if not isinstance(slug, str) or slug not in ['', *[p['slug'] for p in project.get('pages', [])]]:
        raise ValueError('Выберите страницу.')
    html, files = render(project, directory, preview=True, slug=slug)
    policy = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; "
              "form-action 'none'; base-uri 'none'; frame-src 'none'")
    html = html.replace('<head>', f'<head><meta http-equiv="Content-Security-Policy" content="{policy}">', 1)
    style = (WEB / 'site.css').read_text(encoding='utf-8')
    html = html.replace('<link rel="stylesheet" href="/site.css">', '<style>' + style + '</style>')
    remaining = 3 * 1024 * 1024
    omitted = 0
    for path in sorted(set(files)):
        size = path.stat().st_size
        marker = '/assets/' + path.name
        copies = html.count(marker)
        if not copies:
            continue
        if (path.is_symlink() or path != asset_path(path.name, directory) or path.suffix == '.mp4'
                or size * copies > remaining):
            omitted += 1
            continue
        media = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
        uri = 'data:' + media + ';base64,' + b64encode(path.read_bytes()).decode()
        html = html.replace(marker, uri)
        remaining -= size * copies
    return dict(html=html, omitted=omitted)


def proposal(row, ident):
    if row['state'] != 'review':
        return None
    plan = json.loads(row['plan'])
    if (len(plan['projects']) != 1 or plan['projects'][0]['id'] != ident
            or set(plan['tools']) & {'duplicate','preset'}
            or not set(plan['tools']) & {'content','repair','design'}):
        return None
    item = json.loads(row['report'])['projects'][0]
    if item['id'] != ident or not item['changes']:
        return None
    return dict(id=row['id'], revision=plan['projects'][0]['revision'],
                changes=item['changes'], updated=row['updated'])


def pending(store, project):
    with store.connect() as db:
        rows = db.execute("""SELECT id,updated,state,plan,report FROM agent_runs
                             WHERE state='review' AND json_extract(plan,'$.projects[0].id')=?
                             ORDER BY updated DESC LIMIT 10""", (project['id'],))
        return [item for row in rows if (item := proposal(row,project['id'])) and
                item['revision'] == project['revision']]


def decide(store, project, data):
    decision = data.get('decision')
    if data.get('confirmed') is not True or decision not in ('apply','reject'):
        raise ValueError('Проверьте решение и подтвердите его.')
    if (type(data.get('revision')) is not int or project['revision'] != data['revision']
            or data.get('plan') not in [row['id'] for row in pending(store, project)]):
        raise Conflict('Предложение устарело или недоступно.')
    row = studio_agent.step(store, decision, dict(id=data['plan'], confirmed=True))
    return dict(state=row['state'])


def read(store, name, project, dataset=None):
    ident = project['id']
    if name == 'get_site_structure':
        return structure(project)
    if name == 'list_versions':
        return store.history(ident)
    if name == 'run_seo_audit':
        report = check_site(project, store.assets)
        return dict(total=report['total'], findings=report['findings'][:80])
    if name == 'run_mobile_audit':
        pages = [project, *project.get('pages', [])]
        return [dict(page=p['name'], check=label, passed=ok) for p in pages
                for label, ok in mobile_audit(project, store.assets, p.get('slug', ''))]
    with store.connect() as db:
        if name == 'get_deployment_status':
            return deployments(db, ident)
        if name == 'get_analytics':
            return studio_agent.comparison(db, ident)
        if name == 'get_positions':
            return positions(db, ident)
        if name == 'get_research_results' and dataset:
            return studio_agent.investigation(db, dict(id=dataset))
        if name == 'get_expenses':
            month = datetime.now(UTC).strftime('%Y-%m')
            report = finance.report(db, ident, month)
            return dict(month=month, totals=report['totals'], budgets=report['budgets'])
    raise KeyError('Инструмент не разрешён.')
