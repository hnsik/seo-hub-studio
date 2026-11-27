"""Stage, verify, and switch releases on an existing SFTP hosting directory."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from ipaddress import ip_address
import json
from pathlib import Path
from posixpath import join
import re
from stat import S_ISDIR, S_ISLNK, S_ISREG
from urllib.parse import urlsplit
from uuid import uuid4

from deployment_checks import check_page
from deployment_manifest import mark, pages
from domain_expiration import normalize_domain
from render import asset_path, project_assets, site_files
from sftp_transport import FINGERPRINT, connect, credentials
from site_migration import STATIC_PATH, origin, project_revision, staged_files
from storage import Conflict

IDENT = re.compile(r'[a-f0-9]{32}')
USER = re.compile(r'[A-Za-z0-9_.-]{1,64}')
DIRECTORY = re.compile(r'/[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*')
RELEASE = re.compile(r'releases/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,100}')
MAX_BYTES = 80 * 1024 * 1024
MAX_FILES = 1500
CHUNK = 128 * 1024
PLAN_TTL = timedelta(minutes=20)
SEND_TTL = timedelta(minutes=5)
TRANSFER_ERRORS = (ValueError, OSError, EOFError)


class Unconfirmed(ValueError):
    """An attempt to switch the public release may already have taken effect."""


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS sftp_publications(
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL, created TEXT NOT NULL, stage TEXT NOT NULL,
        body TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS sftp_by_project ON sftp_publications(project_id,created DESC)')


def destination(raw):
    host, port, user, root, key = (raw.get(field) for field in ('host', 'port', 'user', 'root', 'fingerprint'))
    if not isinstance(host, str) or len(host) > 255 or '%' in host:
        raise ValueError('Укажите имя хоста или IP-адрес SFTP.')
    try:
        host = str(ip_address(host))
    except ValueError:
        host = normalize_domain(host)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Укажите порт SFTP от 1 до 65535.')
    if not isinstance(user, str) or not USER.fullmatch(user):
        raise ValueError('Укажите имя пользователя SFTP.')
    if not isinstance(root, str) or len(root) > 400 or not DIRECTORY.fullmatch(root):
        raise ValueError('Укажите абсолютный путь к каталогу публикаций SFTP.')
    if not isinstance(key, str) or not FINGERPRINT.fullmatch(key):
        raise ValueError('Нужен проверенный отпечаток сервера SSH в формате SHA256.')
    return dict(host=host, port=port, user=user, root=root, fingerprint=key,
                url=origin(raw.get('url'), target=True) + '/')


def confirmation(target):
    host = '[' + target['host'] + ']' if ':' in target['host'] else target['host']
    return f"{target['user']}@{host}:{target['port']} {target['root']}"


def check_directory(channel, path):
    if not S_ISDIR(channel.lstat(path).st_mode) or channel.normalize(path) != path:
        raise ValueError('Каталог SFTP должен существовать и не перенаправлять запись по ссылке.')


def current(channel, target):
    root = target['root']
    check_directory(channel, root)
    check_directory(channel, join(root, 'releases'))
    pointer = join(root, 'current')
    try:
        mode = channel.lstat(pointer).st_mode
    except FileNotFoundError:
        return None
    if not S_ISLNK(mode):
        raise ValueError('Путь current должен быть символической ссылкой на каталог в releases.')
    value = channel.readlink(pointer)
    if not RELEASE.fullmatch(value):
        raise ValueError('Ссылка current должна вести в releases внутри заданного каталога.')
    check_directory(channel, join(root, value))
    return value


def build(store, project, target, migration):
    if migration is None:
        if any(asset_path(name, store.assets) is None for name in project_assets(project)):
            raise ValueError('В проекте есть недоступные медиафайлы.')
        static = mark(site_files(project, store.assets, public_root=target['url']), project)
    else:
        static = staged_files(store, project['id'], project['revision'], migration, target['url'], MAX_BYTES, MAX_FILES)
    if not 1 <= len(static) <= MAX_FILES:
        raise ValueError('Пакет SFTP превышает допустимое число файлов.')
    remaining = MAX_BYTES
    result = {}
    for name, value in static.items():
        if not STATIC_PATH.fullmatch(name):
            raise ValueError('Некорректный путь в статическом пакете.')
        if isinstance(value, Path):
            with value.open('rb') as stream:
                value = stream.read(remaining + 1)
        remaining -= len(value)
        if remaining < 0:
            raise ValueError('Пакет SFTP превышает 80 МиБ.')
        result[name] = value
    return result


def signatures(files):
    return {name: sha256(value).hexdigest() for name, value in sorted(files.items())}


def timestamp():
    return datetime.now(UTC)


def get(db, studio, ident):
    if not isinstance(ident, str) or not IDENT.fullmatch(ident):
        raise ValueError('Выберите план SFTP.')
    row = db.execute('SELECT * FROM sftp_publications WHERE project_id=? AND id=?', (studio, ident)).fetchone()
    if row is None:
        raise KeyError('План SFTP не найден.')
    return row


def display(row):
    data = json.loads(row['body'])
    state, detail = row['stage'], data['detail']
    if state == 'sending' and timestamp() - datetime.fromisoformat(data['sent_at']) > SEND_TTL:
        state, detail = 'unknown', 'Отправка прервалась. Сверьте ссылку current на сервере.'
    return {key: data.get(key) for key in (
        'target', 'revision', 'operation', 'previous', 'release', 'files', 'migration', 'verification', 'observed'
    )} | {'id': row['id'], 'created': row['created'], 'stage': state, 'detail': detail,
          'confirmation': confirmation(data['target'])}


def history(db, studio):
    return [display(row) for row in db.execute('''SELECT * FROM sftp_publications
        WHERE project_id=? ORDER BY created DESC,id DESC LIMIT 30''', (studio,))]


def save_plan(store, studio, ident, body):
    body.update(detail='', verification=None)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        project_revision(db, studio, body['revision'])
        db.execute('INSERT INTO sftp_publications VALUES (?,?,?,?,?)',
                   (ident, studio, timestamp().isoformat(), 'prepared', json.dumps(body, ensure_ascii=False)))
        return display(get(db, studio, ident))


def prepare(store, project, raw):
    if type(raw.get('revision')) is not int or project['revision'] != raw['revision']:
        raise Conflict('Откройте текущую ревизию перед публикацией.')
    target, authentication = destination(raw), credentials(raw)
    migration = raw.get('migration')
    static = build(store, project, target, migration)
    with connect(target, authentication) as channel:
        previous = current(channel, target)
    ident = uuid4().hex
    return save_plan(store, project['id'], ident, dict(
        target=target, revision=project['revision'], operation='publish', previous=previous,
        release='releases/studio-' + ident, files=signatures(static), migration=migration,
        pages=pages(project, markers=True)))


def prepare_rollback(store, project, raw):
    authentication = credentials(raw)
    with store.connect() as db:
        row = get(db, project['id'], raw.get('plan'))
        old = json.loads(row['body'])
        if row['stage'] != 'published' or not old['previous']:
            raise Conflict('Для отката нужен опубликованный выпуск с предыдущей версией.')
        history_rows = db.execute('SELECT body FROM sftp_publications WHERE project_id=? AND stage=? ORDER BY created DESC',
                                  (project['id'], 'published'))
        known = next((data for saved in history_rows if (data := json.loads(saved['body']))['release'] == old['previous']
                      and data['target'] == old['target'] and data['operation'] == 'publish'), None)
    with connect(old['target'], authentication) as channel:
        if current(channel, old['target']) != old['release']:
            raise Conflict('Ссылка current на сервере изменилась.')
        check_directory(channel, join(old['target']['root'], old['previous']))
    return save_plan(store, project['id'], uuid4().hex, dict(
        target=old['target'], revision=project['revision'], operation='rollback', previous=old['release'],
        release=old['previous'], files={}, expected=known['files'] if known else {},
        pages=known['pages'] if known else []))


@contextmanager
def mutex(channel, root, ident):
    lock = join(root, '.studio-deploy-lock')
    if not absent(channel, lock):
        raise Conflict('На сервере уже есть блокировка публикации SFTP.')
    channel.mkdir(lock, mode=0o700)
    holder = join(lock, ident)
    try:
        with channel.open(holder, 'wx'):
            pass
    except TRANSFER_ERRORS:
        with suppress(*TRANSFER_ERRORS):
            channel.rmdir(lock)
        raise
    try:
        yield
    finally:
        with suppress(*TRANSFER_ERRORS):
            channel.remove(holder)
            channel.rmdir(lock)


def absent(channel, path):
    try:
        channel.lstat(path)
    except FileNotFoundError:
        return True
    return False


def upload(channel, release, files, expected):
    channel.mkdir(release, mode=0o755)
    check_directory(channel, release)
    directories = {release}
    for name, payload in files.items():
        parts = name.split('/')
        parent = release
        for component in parts[:-1]:
            parent = join(parent, component)
            if parent not in directories:
                channel.mkdir(parent, mode=0o755)
                check_directory(channel, parent)
                directories.add(parent)
        path = join(release, name)
        with channel.open(path, 'wx') as remote:
            for offset in range(0, len(payload), CHUNK):
                channel.checkpoint()
                remote.write(payload[offset:offset + CHUNK])
        verify_file(channel, path, expected[name], len(payload), len(payload))


def verify_file(channel, path, expected, budget, size=None):
    metadata = channel.lstat(path)
    if (not S_ISREG(metadata.st_mode) or type(metadata.st_size) is not int
            or not 0 <= metadata.st_size <= budget or (size is not None and metadata.st_size != size)):
        raise ValueError('Проверка файла SFTP не прошла.')
    digest = sha256()
    remaining = metadata.st_size
    with channel.open(path, 'rb') as remote:
        while remaining:
            channel.checkpoint()
            block = remote.read(min(CHUNK, remaining))
            if not block:
                raise ValueError('Версия SFTP содержит неполный файл.')
            digest.update(block)
            remaining -= len(block)
        channel.checkpoint()
        if remote.read(1):
            raise ValueError('Размер файла SFTP изменился во время проверки.')
    if digest.hexdigest() != expected:
        raise ValueError('Контрольная сумма файла на сервере изменилась.')
    return metadata.st_size


def check_known_release(channel, release, expected):
    remaining = MAX_BYTES
    for name, digest in expected.items():
        path = join(release, name)
        check_directory(channel, path.rsplit('/', 1)[0])
        remaining -= verify_file(channel, path, digest, remaining)


def promote(channel, target, previous, release, ident):
    root = target['root']
    if current(channel, target) != previous:
        raise Conflict('Ссылка current изменилась после подготовки плана.')
    check_directory(channel, join(root, release))
    temporary = join(root, '.studio-next-' + ident)
    channel.symlink(release, temporary)
    try:
        channel.posix_rename(temporary, join(root, 'current'))
        if current(channel, target) != release:
            raise Unconfirmed('Сервер не подтвердил активную версию.')
    except TRANSFER_ERRORS as exc:
        raise Unconfirmed('Сверьте активную версию SFTP перед повтором.') from exc
    finally:
        with suppress(*TRANSFER_ERRORS):
            channel.remove(temporary)


def update(db, row, stage, data):
    db.execute('UPDATE sftp_publications SET stage=?,body=? WHERE id=?',
               (stage, json.dumps(data, ensure_ascii=False), row['id']))
    return display(get(db, row['project_id'], row['id']))


def publish(store, project, raw):
    ident, authentication = raw.get('plan'), credentials(raw)
    with store.connect() as db:
        row = get(db, project['id'], ident)
        if row['stage'] != 'prepared':
            return display(row)
        data = json.loads(row['body'])
    target = data['target']
    if raw.get('confirm') != confirmation(target):
        raise ValueError('Подтвердите точное назначение SFTP из плана.')
    if timestamp() - datetime.fromisoformat(row['created']) > PLAN_TTL:
        raise Conflict('Срок действия плана истёк.')
    if data['revision'] != project['revision']:
        raise Conflict('Проект изменился. Подготовьте новый план.')
    static = {} if data['operation'] == 'rollback' else build(store, project, target, data['migration'])
    if signatures(static) != data['files']:
        raise Conflict('Файлы проекта изменились после подготовки плана.')
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = get(db, project['id'], ident)
        if row['stage'] != 'prepared':
            return display(row)
        project_revision(db, project['id'], data['revision'])
        data['sent_at'] = timestamp().isoformat()
        update(db, row, 'sending', data)
    stage = 'published'
    promoted = False
    try:
        with connect(target, authentication) as channel:
            current(channel, target)
            with mutex(channel, target['root'], ident):
                if current(channel, target) != data['previous']:
                    raise Conflict('Ссылка current изменилась после подготовки плана.')
                if data['operation'] == 'publish':
                    upload(channel, join(target['root'], data['release']), static, data['files'])
                else:
                    check_known_release(channel, join(target['root'], data['release']), data['expected'])
                with store.connect() as db:
                    project_revision(db, project['id'], data['revision'])
                promote(channel, target, data['previous'], data['release'], ident)
                promoted = True
    except Unconfirmed as exc:
        stage, data['detail'] = 'unknown', str(exc)
    except Conflict as exc:
        stage, data['detail'] = 'conflict', str(exc)
    except TRANSFER_ERRORS as exc:
        stage = 'unknown' if promoted else 'failed'
        data['detail'] = str(exc) if isinstance(exc, ValueError) else 'Операция SFTP прервана. Проверьте сервер.'
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        latest = get(db, project['id'], ident)
        if latest['stage'] != 'sending':
            return display(latest)
        return update(db, row, stage, data)


def reconcile(store, studio, raw):
    authentication = credentials(raw)
    with store.connect() as db:
        row = get(db, studio, raw.get('plan'))
        if display(row)['stage'] != 'unknown':
            raise Conflict('Сверка доступна для неподтверждённой отправки SFTP.')
        data = json.loads(row['body'])
    with connect(data['target'], authentication) as channel:
        data['observed'] = current(channel, data['target'])
    stage = 'published' if data['observed'] == data['release'] else 'unknown'
    data['detail'] = ('Сервер указывает на выбранную версию.' if stage == 'published'
                      else 'Текущая ссылка сервера указывает на другой выпуск или отсутствует.')
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        latest = get(db, studio, row['id'])
        if display(latest)['stage'] != 'unknown':
            return display(latest)
        return update(db, row, stage, data)


def verify(store, studio, ident):
    with store.connect() as db:
        row = get(db, studio, ident)
        if row['stage'] != 'published':
            raise Conflict('Сначала подтвердите публикацию SFTP.')
        data = json.loads(row['body'])
    address = urlsplit(data['target']['url'])
    host = address.scheme + '://' + address.netloc
    planned = [dict(page, path=address.path.rstrip('/') + page['path'])
               for page in data['pages'] or [{'path': '/'}]]
    with ThreadPoolExecutor(max_workers=5) as worker:
        report = list(worker.map(lambda page: check_page(host, page), planned))
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = get(db, studio, ident)
        data = json.loads(row['body'])
        data['verification'] = dict(at=timestamp().isoformat(), pages=report)
        return update(db, row, row['stage'], data)
