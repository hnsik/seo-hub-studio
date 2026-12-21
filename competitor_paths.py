"""User-confirmed availability checks of paths removed from two observed sitemaps."""
from datetime import UTC, datetime
import json
from urllib.parse import urlsplit

import competitors
from importer import fetch_resource, origin
from render import external


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS competitor_path_checks(
        project TEXT NOT NULL, older TEXT NOT NULL, newer TEXT NOT NULL, path TEXT NOT NULL,
        checked TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(project, older, newer, path))''')


def saved(db, project, before, after):
    rows = db.execute('''SELECT path,checked,result FROM competitor_path_checks
                         WHERE project=? AND older=? AND newer=? ORDER BY path''', (project, before, after))
    return [dict(json.loads(item['result']), path=item['path'], checked=item['checked']) for item in rows]


def target(db, project, data):
    before, after, path = (data.get(key) for key in ('before','after','path'))
    if data.get('confirmed') is not True or not isinstance(path, str):
        raise ValueError('Подтвердите проверку выбранного пути.')
    a = competitors.detail(db, project, before)
    b = competitors.detail(db, project, after)
    order = [r['id'] for r in db.execute('''SELECT id FROM competitor_snapshots WHERE project_id=?
                        AND id IN (?,?) ORDER BY created,rowid''', (project, before, after))]
    if (order != [before, after] or a['requested'] != b['requested']
            or any(row.get('input') != 'url' or not row['public'].get('sitemap', {}).get('complete')
                   for row in (a, b))):
        raise ValueError('Нужны два последовательных по времени снимка URL с полными картами.')
    old, new = a['public'], b['public']
    if (path not in old['sitemap']['paths'] or path in new['sitemap']['paths']
            or not path.startswith('/') or path.startswith('//') or any(c in path for c in '?#\\')
            or origin(old['address']) != origin(new['address'])):
        raise ValueError('Выберите исчезнувший путь из карты этого сайта.')
    address = urlsplit(new['address'])._replace(path=path, query='', fragment='').geturl()
    if len(address) > 2000 or not external(address) or origin(address) != origin(new['address']):
        raise ValueError('Некорректный адрес страницы.')
    return address


def check(store, project, data):
    with store.connect() as db:
        address = target(db, project, data)
    observed, chain = {}, []
    try:
        fetch_resource(address, None, 0, time_limit=8, observation=observed, status_chain=chain, same_origin=True)
    except ValueError:
        # A redirect to another origin is never followed. Leave the destination unconfirmed.
        state = 'unknown'
    else:
        status = observed.get('status')
        if status in (404, 410):
            state = 'missing'
        elif status in (401, 403):
            state = 'restricted'
        elif status is not None and 200 <= status < 300:
            state = 'redirected' if len(chain) > 1 else 'available'
        else:
            state = 'unknown'
    checked = datetime.now(UTC).isoformat()
    result = dict(state=state, codes=chain)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if target(db, project, data) != address:
            raise ValueError('Данные изменились. Повторите сравнение.')
        db.execute('''INSERT INTO competitor_path_checks VALUES (?,?,?,?,?,?)
                      ON CONFLICT(project,older,newer,path) DO UPDATE SET result=excluded.result,checked=excluded.checked
                      WHERE excluded.checked>=competitor_path_checks.checked''',
                   (project, data['before'], data['after'], data['path'], checked, json.dumps(result)))
    return dict(result, path=data['path'], checked=checked)
