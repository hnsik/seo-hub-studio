"""Prepare a portable site package and verify the staged copy before cutover."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.parse import urldefrag, urlsplit
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from backup import make_backup
from deployment_checks import check_page
import deployment_manifest
import dns_manager
from domain_expiration import normalize_domain
from importer import fetch_resource
import link_checks
from render import canonical, external, site_files
from storage import Conflict

PACKAGE_LIMIT = 100 * 1024 * 1024
IDENT = re.compile(r'[a-f0-9]{32}')
TEXT_TYPES = {'text/plain', 'text/xml', 'application/xml', 'application/octet-stream'}


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS site_migrations(
        id TEXT PRIMARY KEY, project TEXT NOT NULL, revision INTEGER NOT NULL,
        created TEXT NOT NULL, body TEXT NOT NULL, bundle BLOB NOT NULL, verification TEXT
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS migrations_by_project ON site_migrations(project,created DESC)')


def origin(value, target=False):
    if not isinstance(value, str) or len(value) > 500 or not external(value.strip()):
        raise ValueError('Укажите публичный адрес главной страницы.')
    parts = urlsplit(value.strip())
    host = normalize_domain(parts.hostname)
    if (parts.path not in ('', '/') or parts.query or parts.fragment
            or parts.port not in (None, 443 if parts.scheme == 'https' else 80)
            or (target and parts.scheme != 'https')):
        raise ValueError('Укажите адрес сайта без пути и параметров. Новый адрес должен использовать HTTPS.')
    return parts.scheme + '://' + host


def project_revision(db, ident, revision):
    row = db.execute('SELECT revision FROM projects WHERE id=?', (ident,)).fetchone()
    if row is None or row['revision'] != revision:
        raise Conflict('Проект изменился. Подготовьте пакет для текущей ревизии.')


def analytics_targets(db, project):
    return [dict(row) for row in db.execute('''SELECT provider,target FROM analytics_connections WHERE project_id=?
        UNION SELECT provider,target FROM analytics_daily WHERE project_id=?
        UNION SELECT provider,target FROM traffic_daily WHERE project_id=?
        ORDER BY provider,target''', (project, project, project))]


def instructions(manifest):
    return '\n'.join([
        'Перенос сайта SEO Hub Studio',
        'Рабочий адрес: ' + manifest['source'],
        'Временный HTTPS-адрес: ' + manifest['target'],
        'Ревизия: ' + str(manifest['revision']),
        '',
        '1. Разместите содержимое каталога site на новом хостинге.',
        '2. Проверьте подготовленный пакет по временному адресу в Studio.',
        '3. Сохраните текущую конфигурацию DNS и значения записей рабочего домена.',
        '4. Подключите рабочий домен на новом хостинге. Сохраните старое размещение.',
        '5. Переключите DNS и проверьте HTTPS, страницы и аналитику на рабочем домене.',
        '',
        'Откат: восстановите сохранённые DNS-записи и прежнее назначение домена.',
        'Сверьте рабочий HTTPS и доступность страниц на старом размещении.',
        'Резервная копия исходного проекта: backup/project.zip.',
        *(['Снимок записей рабочего имени: backup/dns.json. Сверьте записи перед переключением.'] if manifest['dns'] else []),
        'Идентификаторы ресурсов аналитики: migration.json.',
        '',
    ])


def pack(files, project_backup, manifest, dns):
    dns_body = json.dumps(dns, ensure_ascii=False, indent=2).encode() if dns else b''
    size = len(project_backup) + len(dns_body) + sum(value.stat().st_size if isinstance(value, Path) else len(value)
                                     for value in files.values())
    if size > PACKAGE_LIMIT:
        raise ValueError('Размер пакета переноса превышает 100 МиБ.')
    buffer = BytesIO()
    with ZipFile(buffer, 'w', ZIP_DEFLATED) as archive:
        for key, value in files.items():
            if isinstance(value, Path):
                archive.write(value, 'site/' + key)
            else:
                archive.writestr('site/' + key, value)
        archive.writestr('backup/project.zip', project_backup, compress_type=ZIP_STORED)
        if dns_body:
            archive.writestr('backup/dns.json', dns_body)
        archive.writestr('migration.json', json.dumps(manifest, ensure_ascii=False, indent=2))
        archive.writestr('CUTOVER.txt', instructions(manifest))
    return buffer.getvalue()


def prepare(store, project, raw):
    revision = raw.get('revision')
    if type(revision) is not int or revision != project['revision']:
        raise Conflict('Откройте актуальную ревизию проекта перед переносом.')
    public_address = canonical(project)
    if not public_address:
        raise ValueError('Укажите рабочий публичный адрес в SEO-настройках проекта.')
    source = origin(public_address)
    target = origin(raw.get('target'), target=True)
    if urlsplit(source).hostname == urlsplit(target).hostname:
        raise ValueError('Укажите временный адрес нового размещения с другим DNS-именем.')
    dns_settings = raw.get('dns')
    dns = None
    if dns_settings is not None:
        if not isinstance(dns_settings, dict):
            raise ValueError('Проверьте параметры снимка Cloudflare.')
        dns = dns_manager.read(dict(dns_settings, name=urlsplit(source).hostname))
    snapshot = make_backup(project, store.assets)
    files = deployment_manifest.mark(site_files(project, store.assets), project)
    local_links, _ = link_checks.inventory(project, store.assets)
    external_links = list(dict.fromkeys(urldefrag(row['target']).url for row in local_links if row['kind'] == 'external'))
    broken = [row for row in local_links if row.get('status') == 'broken']
    checksums = {name: sha256(files[name]).hexdigest() for name in ('robots.txt', 'sitemap.xml') if name in files}
    created = datetime.now(UTC).isoformat()
    ident = uuid4().hex
    with store.connect() as db:
        analytics = analytics_targets(db, project['id'])
    manifest = dict(format=1, id=ident, project=project['id'], name=project['name'], revision=revision,
                    source=source, target=target, created=created, analytics=analytics,
                    pages=deployment_manifest.pages(project, markers=True), checksums=checksums,
                    external_links=external_links, broken_local_links=broken,
                    dns=dict(zone=dns['zone'], name=dns['name'], count=len(dns['records'])) if dns else None)
    payload = pack(files, snapshot, manifest, dns)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        project_revision(db, project['id'], revision)
        db.execute('INSERT INTO site_migrations VALUES(?,?,?,?,?,?,NULL)',
                   (ident, project['id'], revision, created, json.dumps(manifest, ensure_ascii=False), payload))
    return manifest


def get_row(db, project, ident, include_bundle=False):
    if not isinstance(ident, str) or not IDENT.fullmatch(ident):
        raise ValueError('Выберите сохранённый план переноса.')
    column = 'bundle' if include_bundle else 'body,verification'
    row = db.execute(f'SELECT {column} FROM site_migrations WHERE id=? AND project=?', (ident, project)).fetchone()
    if row is None:
        raise KeyError('План переноса не найден.')
    return row


def plan_history(db, project):
    return [dict(json.loads(row['body']), verification=json.loads(row['verification']) if row['verification'] else None)
            for row in db.execute('''SELECT body,verification FROM site_migrations
                WHERE project=? ORDER BY created DESC,id DESC LIMIT 20''', (project,))]


def check_document(target, item):
    name, digest = item
    try:
        payload, _, _ = fetch_resource(target + '/' + name, TEXT_TYPES, 512_000, time_limit=7, same_origin=True)
    except ValueError:
        return dict(file=name, state='unavailable')
    return dict(file=name, state='verified' if sha256(payload).hexdigest() == digest else 'different')


def verify(store, project, ident, offset=0):
    if type(offset) is not int or offset < 0:
        raise ValueError('Некорректное продолжение проверки ссылок.')
    started = datetime.now(UTC).isoformat()
    with store.connect() as db:
        plan = get_row(db, project, ident)
        manifest = json.loads(plan['body'])
        project_revision(db, project, manifest['revision'])
    prior = json.loads(plan['verification']) if offset and plan['verification'] else None
    if offset and (not prior or prior['checked_links'] != offset or offset >= len(manifest['external_links'])):
        raise Conflict('Отчёт изменился. Обновите историю переноса.')
    target = manifest['target']
    links = manifest['external_links'][offset:offset + link_checks.NETWORK_BATCH]
    with ThreadPoolExecutor(max_workers=5) as worker:
        if prior:
            pages, documents = prior['pages'], prior['documents']
        else:
            pages = list(worker.map(lambda page: check_page(target, page), manifest['pages']))
            documents = list(worker.map(lambda item: check_document(target, item), manifest['checksums'].items()))
        external_links = [dict(address=url, **row) for url, row in zip(links, worker.map(link_checks.public_status, links), strict=True)]
    if prior:
        external_links = prior['links'] + external_links
    complete = len(external_links) == len(manifest['external_links'])
    ready = (all(row['state'] == 'verified' for row in pages + documents)
             and not manifest['broken_local_links'] and complete
             and all(row['status'] in ('ok', 'redirected') for row in external_links))
    result = dict(started=started, at=datetime.now(UTC).isoformat(), pages=pages, documents=documents, links=external_links,
                  https_verified=bool(pages[0]['chain']),
                  checked_links=len(external_links), total_links=len(manifest['external_links']), ready=ready)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        project_revision(db, project, manifest['revision'])
        encoded = json.dumps(result, ensure_ascii=False)
        if prior:
            updated = db.execute('UPDATE site_migrations SET verification=? WHERE id=? AND project=? AND verification=?',
                                 (encoded, ident, project, plan['verification']))
            if not updated.rowcount:
                raise Conflict('Отчёт изменился. Обновите историю переноса.')
        else:
            db.execute('''UPDATE site_migrations SET verification=? WHERE id=? AND project=?
                          AND (verification IS NULL OR json_extract(verification,'$.started')<=?)''',
                       (encoded, ident, project, started))
    return result
