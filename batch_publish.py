"""Prepare and submit a confirmed batch to existing Vercel projects."""
from datetime import UTC, datetime
import json
import re
from uuid import uuid4

from bulk_styles import selected_projects
import compliance
import deployment_checks
import editorial
import publishing
from site_center import audit_project
from storage import Conflict


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS publication_batches(
        id TEXT PRIMARY KEY, created TEXT NOT NULL, stage TEXT NOT NULL, body TEXT NOT NULL
    )''')


def build(project, directory, mode):
    try:
        return publishing.deployment_files(project, directory, mode == 'production')
    except (ValueError, OSError) as error:
        raise ValueError(f'Сайт «{project["name"]}»: {error}') from error


def prepare(store, raw):
    selection = raw.get('projects')
    projects = selected_projects(store, selection)
    team, _ = publishing.destination(raw)
    mode = publishing.environment(raw)
    rows, targets, domains = [], set(), set()
    for item in selection:
        project = projects[item['id']]
        _, target = publishing.destination(item, include_project=True)
        domain = publishing.production_domain(project, item.get('confirmation')) if mode == 'production' else ''
        if target in targets or (domain and domain in domains):
            raise ValueError('Каждому сайту необходим отдельный проект Vercel и отдельный домен Production.')
        targets.add(target)
        domains.add(domain)
        build(project, store.assets, mode)
        checks = audit_project(project, store.assets)
        checks['content'] = editorial.review(project)['warnings'][:10]
        rows.append(dict(id=project['id'], revision=project['revision'], name=project['name'],
                         target=target, domain=domain, result='waiting', checks=checks,
                         geo=project.get('organization', {}).get('geo', '')))
    batch = dict(id=uuid4().hex, created=datetime.now(UTC).isoformat(), stage='planned',
                 mode=mode, team=team, projects=rows, check_after_publish=raw.get('check_after_publish') is True)
    with store.connect() as db:
        db.execute('INSERT INTO publication_batches VALUES (?,?,?,?)',
                   (batch['id'], batch['created'], batch['stage'], json.dumps(batch, ensure_ascii=False)))
    return batch


def load(db, ident):
    if not isinstance(ident, str) or not re.fullmatch(r'[a-f0-9]{32}', ident):
        raise ValueError('Укажите пакет публикации.')
    row = db.execute('SELECT body FROM publication_batches WHERE id=?', (ident,)).fetchone()
    if row is None:
        raise KeyError('Пакет публикации не найден.')
    return json.loads(row['body'])


def persist(db, batch):
    db.execute('UPDATE publication_batches SET stage=?, body=? WHERE id=?',
               (batch['stage'], json.dumps(batch, ensure_ascii=False), batch['id']))


def with_deployments(db, batch):
    for row in batch['projects']:
        if row.get('deployment_id'):
            row['deployment'] = publishing.get_deployment(db, row['id'], row['deployment_id'])
    return batch


def status(db, ident):
    return with_deployments(db, load(db, ident))


def history(db):
    return [with_deployments(db, json.loads(row['body'])) for row in db.execute(
        "SELECT body FROM publication_batches WHERE stage!='planned' ORDER BY created DESC,rowid DESC LIMIT 20")]


def run(store, raw):
    if raw.get('confirmed') is not True:
        raise ValueError('Подтвердите публикацию выбранных сайтов.')
    token = publishing.access_token(raw)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        batch = load(db, raw.get('batch'))
        if batch['stage'] != 'planned':
            return with_deployments(db, batch)
        batch['stage'] = 'checking'
        persist(db, batch)

    try:
        projects = selected_projects(store, batch['projects'])
        files = {project['id']: build(project, store.assets, batch['mode']) for project in projects.values()}
        with store.connect() as db:
            for row in batch['projects']:
                compliance.allow_automatic(db, row['id'])
        names = {}
        for row in batch['projects']:
            try:
                names[row['id']] = publishing.verify_target(token, batch['team'], row['target'], row['domain'])
            except ValueError as error:
                raise ValueError(f'Сайт «{row["name"]}»: {error}') from error
        selected_projects(store, batch['projects'])
    except (Conflict, KeyError, ValueError) as error:
        batch.update(stage='blocked', message=str(error))
        with store.connect() as db:
            persist(db, batch)
        return batch

    batch['stage'] = 'running'
    for row in batch['projects']:
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                compliance.allow_automatic(db, row['id'])
            except compliance.Restricted as error:
                row.update(result='restricted', error=str(error))
                persist(db, batch)
                continue
            row['result'] = 'sending'
            persist(db, batch)
        try:
            result = publishing.submit(token, batch['team'], row['target'], names[row['id']],
                                       batch['mode'], row['domain'], files[row['id']])
        except publishing.Rejected as error:
            row.update(result='rejected', error=str(error))
        except ValueError:
            row.update(result='unknown', error='Проверьте раздел Deployments в Vercel перед повтором.')
        else:
            with store.connect() as db:
                saved = publishing.record(db, projects[row['id']], result, row['target'], batch['team'])
                if batch.get('check_after_publish'):
                    deployment_checks.schedule(db, 'vercel', saved)
                row.update(result='submitted', deployment_id=result['id'])
                persist(db, batch)
            continue
        with store.connect() as db:
            persist(db, batch)
    batch['stage'] = 'finished'
    with store.connect() as db:
        persist(db, batch)
        return status(db, batch['id'])
