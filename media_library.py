"""Local media catalog with source and rights metadata."""
from collections import Counter, defaultdict
import csv
from io import StringIO
import json

from backup import write_asset
from research import spreadsheet_cell
from render import ASSET, WEB, asset_path, block_media_names, media_names

METADATA = ('title', 'source', 'rights')
USAGE_SCOPES = {'exclusive', 'shared', 'unused'}
PAGE_SIZE = 24


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS media_metadata (
        filename TEXT PRIMARY KEY, title TEXT NOT NULL, source TEXT NOT NULL, rights TEXT NOT NULL
    )''')


def saved_projects(db):
    """Include archived projects, but not history or temporary previews."""
    for row in db.execute('SELECT id, revision, body FROM projects ORDER BY name, id'):
        yield row['id'], row['revision'], json.loads(row['body'])


def project_counts(db):
    counts = Counter()
    for _, _, item in saved_projects(db):
        counts.update(media_names(item))
    return counts


def placements(project):
    found = defaultdict(list)
    for key, value in [('Логотип', project.get('logo', {}).get('asset')), ('Favicon', project.get('favicon'))]:
        if value:
            found[value].append(key)
    for size, name in project.get('favicon_sizes', {}).items():
        found[name].append(f'Favicon {size}')
    for page in [project, *project.get('pages', [])]:
        filename = page['slug'] + '.html' if page.get('slug') else 'index.html'
        if image := page.get('social_image'):
            found[image].append(f'{filename} · карточка соцсетей')
        for index, item in enumerate(page['blocks'], start=1):
            for name in set(block_media_names(item)):
                found[name].append(f'{filename} · блок {index}')
    return found


def usage(db, filename, offset):
    if not ASSET.fullmatch(filename) or not 0 <= offset <= 100_000:
        raise ValueError('Проверьте имя файла и начало списка.')
    items = []
    count = 0
    for ident, revision, project in saved_projects(db):
        if filename not in media_names(project):
            continue
        if offset <= count < offset + PAGE_SIZE:
            places = placements(project)[filename]
            items.append(dict(id=ident, name=project['name'], revision=revision, places=places[:12],
                              total=len(places), archived=bool(project.get('organization', {}).get('archived'))))
        count += 1
    return dict(total=count, items=items, next_offset=offset + PAGE_SIZE if count > offset + PAGE_SIZE else None)


def catalog(db, project, directory, query='', scope='all', offset=0):
    if len(query) > 240 or scope not in {'all', 'project', 'image', 'video', 'missing', *USAGE_SCOPES} or not 0 <= offset <= 100_000:
        raise ValueError('Некорректный фильтр библиотеки.')
    used = media_names(project)
    counts = project_counts(db) if scope in USAGE_SCOPES else None
    if scope == 'exclusive':
        names = {name for name in used if counts[name] == 1}
    elif scope == 'shared':
        names = {name for name in used if counts[name] > 1}
    elif scope in {'project', 'missing'}:
        names = used
    else:
        roots = (directory,) if scope == 'unused' else (directory, WEB / 'assets')
        names = {entry.name for root in roots for entry in root.iterdir()
                 if ASSET.fullmatch(entry.name) and not entry.is_symlink() and entry.is_file()}
        if scope == 'unused':
            names.difference_update(counts)
        else:
            names.update(used)
    metadata = {row['filename']: dict(row) for row in db.execute('SELECT * FROM media_metadata')}
    found = []
    for name in sorted(names):
        video = name.endswith('.mp4')
        if scope == 'image' and video or scope == 'video' and not video:
            continue
        entry = metadata.get(name, {})
        values = {k: entry.get(k, '') for k in METADATA}
        if query.casefold() not in ' '.join((name, *values.values())).casefold():
            continue
        path = asset_path(name, directory)
        if path and path.is_symlink():
            path = None
        if scope == 'missing' and path is not None:
            continue
        found.append(dict(values, filename=name, kind='video' if video else 'image',
                          project=name in used, size=path.stat().st_size if path else None))
    return dict(total=len(found), items=found[offset:offset + PAGE_SIZE])


def project_csv(db, project, directory):
    out = StringIO(newline='')
    writer = csv.writer(out)
    writer.writerow(['Проект', 'Версия', 'Файл', 'Размер в байтах', 'Название', 'Источник', 'Права',
                     'Используется в проектах', 'Расположение в этом проекте'])
    counts = project_counts(db)
    for name, places in sorted(placements(project).items()):
        metadata = db.execute('SELECT title,source,rights FROM media_metadata WHERE filename=?', (name,)).fetchone()
        path = asset_path(name, directory)
        size = path.stat().st_size if path and not path.is_symlink() else 'Отсутствует'
        row = [project['name'], project['revision'], name, size, *(metadata or ('', '', '')),
               counts[name], ' / '.join(places)]
        writer.writerow(spreadsheet_cell(cell) for cell in row)
    return out.getvalue().encode('utf-8-sig')


def store_copies(db, directory, project, copies):
    used = media_names(project)
    results = []
    for copy, raw in copies:
        name, original = copy['filename'], copy['original']
        if name != original:
            source = db.execute('SELECT title, source, rights FROM media_metadata WHERE filename=?', (original,)).fetchone()
            title, origin, rights = source if source else ('', '', '')
            extension = 'JPEG' if name.endswith('.jpg') else name.rsplit('.', 1)[-1].upper()
            copy_title = f'{(title or original)[:180 - len(extension) - 3]} · {extension}'
            db.execute('INSERT OR IGNORE INTO media_metadata VALUES (?,?,?,?)',
                       (name, copy_title, origin or original, rights))
            write_asset(directory, name, raw)
        values = db.execute('SELECT title, source, rights FROM media_metadata WHERE filename=?', (name,)).fetchone()
        results.append(dict(copy, **(dict(values) if values else dict.fromkeys(METADATA, '')),
                            kind='image', project=name in used))
    return results

def update(db, raw, directory):
    name = raw.get('filename', '')
    if not isinstance(name, str) or not asset_path(name, directory):
        raise KeyError('Медиафайл не найден.')
    values = []
    for key, limit in [('title', 180), ('source', 500), ('rights', 500)]:
        content = raw.get(key, '')
        if not isinstance(content, str) or len(content) > limit:
            raise ValueError('Запись превышает ограничение длины поля.')
        values.append(content.strip())
    db.execute('''INSERT INTO media_metadata VALUES (?,?,?,?)
                  ON CONFLICT(filename) DO UPDATE SET title=excluded.title,source=excluded.source,rights=excluded.rights''',
               (name, *values))
