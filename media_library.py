"""Local media catalog with source and rights metadata."""
from render import ASSET, WEB, all_blocks, asset_path

def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS media_metadata (
        filename TEXT PRIMARY KEY, title TEXT NOT NULL, source TEXT NOT NULL, rights TEXT NOT NULL
    )''')

def catalog(db, project, directory, query='', scope='all', offset=0):
    if len(query) > 240 or scope not in {'all', 'project', 'image', 'video'} or not 0 <= offset <= 100_000:
        raise ValueError('Некорректный фильтр библиотеки.')
    names = {entry.name for root in (directory, WEB / 'assets') for entry in root.iterdir()
             if ASSET.fullmatch(entry.name) and entry.is_file()}
    used = {block['image'] for block in all_blocks(project) if block['image']}
    names |= used
    metadata = {row['filename']: dict(row) for row in db.execute('SELECT * FROM media_metadata')}
    found = []
    for name in sorted(names):
        video = name.endswith('.mp4')
        if (scope == 'project' and name not in used or scope == 'image' and video
                or scope == 'video' and not video):
            continue
        entry = metadata.get(name, {})
        values = {k: entry.get(k, '') for k in ('title', 'source', 'rights')}
        if query.casefold() not in ' '.join((name, *values.values())).casefold():
            continue
        path = asset_path(name, directory)
        found.append(dict(values, filename=name, kind='video' if video else 'image',
                          project=name in used, size=path.stat().st_size if path else None))
    return dict(total=len(found), items=found[offset:offset + 24])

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
