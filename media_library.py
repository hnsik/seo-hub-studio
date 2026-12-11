"""Local media catalog with source and rights metadata."""
from backup import write_asset
from render import ASSET, WEB, asset_path, media_names

METADATA = ('title', 'source', 'rights')


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS media_metadata (
        filename TEXT PRIMARY KEY, title TEXT NOT NULL, source TEXT NOT NULL, rights TEXT NOT NULL
    )''')

def catalog(db, project, directory, query='', scope='all', offset=0):
    if len(query) > 240 or scope not in {'all', 'project', 'image', 'video', 'missing'} or not 0 <= offset <= 100_000:
        raise ValueError('Некорректный фильтр библиотеки.')
    names = {entry.name for root in (directory, WEB / 'assets') for entry in root.iterdir()
             if ASSET.fullmatch(entry.name) and entry.is_file()}
    used = media_names(project)
    names |= used
    metadata = {row['filename']: dict(row) for row in db.execute('SELECT * FROM media_metadata')}
    found = []
    for name in sorted(names):
        video = name.endswith('.mp4')
        if (scope in {'project', 'missing'} and name not in used or scope == 'image' and video
                or scope == 'video' and not video):
            continue
        entry = metadata.get(name, {})
        values = {k: entry.get(k, '') for k in METADATA}
        if query.casefold() not in ' '.join((name, *values.values())).casefold():
            continue
        path = asset_path(name, directory)
        if scope == 'missing' and path is not None:
            continue
        found.append(dict(values, filename=name, kind='video' if video else 'image',
                          project=name in used, size=path.stat().st_size if path else None))
    return dict(total=len(found), items=found[offset:offset + 24])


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
