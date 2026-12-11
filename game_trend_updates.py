"""Track subsequent imports in explicitly selected GEO series and report new observations."""
from collections import defaultdict
from hashlib import sha256
import json

import games
import trends

DIMENSIONS = tuple(key for key in trends.DIMENSIONS if key != 'query') + ('interest_scale',)


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS game_trend_follows(
        game TEXT PRIMARY KEY, watch TEXT NOT NULL, dataset_name TEXT NOT NULL, origin TEXT NOT NULL, enabled INTEGER NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS game_trend_follow_name ON game_trend_follows(dataset_name,enabled)')
    db.execute('''CREATE TABLE IF NOT EXISTS game_trend_points(
        watch TEXT NOT NULL, scope TEXT NOT NULL, day TEXT NOT NULL, value REAL NOT NULL, ambiguous INTEGER NOT NULL,
        PRIMARY KEY(watch,scope,day))''')
    db.execute('''CREATE TABLE IF NOT EXISTS game_trend_related(
        watch TEXT NOT NULL, scope TEXT NOT NULL, query_key TEXT NOT NULL, query TEXT NOT NULL, day TEXT NOT NULL,
        PRIMARY KEY(watch,scope,query_key))''')
    db.execute('''CREATE TABLE IF NOT EXISTS game_trend_alerts(
        watch TEXT NOT NULL, scope TEXT NOT NULL, previous TEXT NOT NULL, latest TEXT NOT NULL,
        before REAL NOT NULL, after REAL NOT NULL, reviewed INTEGER NOT NULL,
        PRIMARY KEY(watch,scope))''')


def origin(source):
    src = source or {}
    return json.dumps([src.get(k) for k in ('provider', 'target', 'region_id', 'device', 'language', 'query', 'country', 'datasets')],
                      sort_keys=True, ensure_ascii=False)


def observations(rows, options):
    needle, metric = games.identity(options['query']), options['metric']
    for row in rows:
        if row.get('period_start') and row['period_start'] != row['date']:
            continue
        if games.identity(row['query']) != needle or row.get(metric) is None:
            continue
        parts = [row.get(k, '') for k in DIMENSIONS]
        if metric == 'volume':
            parts[-1] = ''
        elif not parts[-1]:
            continue
        yield json.dumps(parts, ensure_ascii=False), row['date'], row[metric]


def configure(db, game, dataset, options, enabled):
    if type(enabled) is not bool:
        raise ValueError('Проверьте настройку наблюдения за новыми импортами.')
    key = json.dumps([game, dataset['id'], games.identity(options['query']), options['metric']], ensure_ascii=False)
    watch = sha256(key.encode()).hexdigest()
    if enabled and not any(observations(dataset['rows'], options)):
        raise ValueError('Для наблюдения нужно хотя бы одно дневное значение выбранной метрики.')
    db.execute('''INSERT INTO game_trend_follows VALUES (?,?,?,?,?) ON CONFLICT(game) DO UPDATE SET
               watch=excluded.watch,dataset_name=excluded.dataset_name,origin=excluded.origin,enabled=excluded.enabled''',
               (game, watch, dataset['name'], origin(dataset.get('source')), int(enabled)))
    if enabled:
        add_points(db, watch, observations(dataset['rows'], options))


def add_points(db, watch, points):
    db.executemany('''INSERT INTO game_trend_points VALUES (?,?,?,?,0) ON CONFLICT(watch,scope,day)
                   DO UPDATE SET ambiguous=1 WHERE value<>excluded.value''',
                   ((watch, scope, day, value) for scope, day, value in points))


def update_alert(db, watch, scope):
    latest = db.execute('''SELECT day,value,ambiguous FROM game_trend_points WHERE watch=? AND scope=?
                        ORDER BY day DESC LIMIT 2''', (watch, scope)).fetchall()
    if len(latest) < 2 or any(row['ambiguous'] for row in latest) or latest[0]['value'] == latest[1]['value']:
        db.execute('DELETE FROM game_trend_alerts WHERE watch=? AND scope=?', (watch, scope))
        return
    after, before = latest
    db.execute('''INSERT INTO game_trend_alerts VALUES (?,?,?,?,?,?,0) ON CONFLICT(watch,scope)
        DO UPDATE SET previous=excluded.previous,latest=excluded.latest,before=excluded.before,after=excluded.after,reviewed=0
        WHERE previous<>excluded.previous OR latest<>excluded.latest OR before<>excluded.before OR after<>excluded.after''',
               (watch, scope, before['day'], after['day'], before['value'], after['value']))


def related_rows(db, watch):
    return [dict(zip(DIMENSIONS[:-1], json.loads(r['scope'])), query=r['query'], date=r['day']) for r in
            db.execute('SELECT scope,query,day FROM game_trend_related WHERE watch=? ORDER BY day DESC', (watch,))]


def observe(db, dataset):
    subscriptions = db.execute('''SELECT f.watch,v.query,v.metric FROM game_trend_follows f
        JOIN game_trend_views v ON v.game=f.game JOIN games g ON g.id=v.game
        WHERE f.dataset_name=? AND f.origin=? AND f.enabled=1 AND json_extract(g.body,'$.watched')=1''',
                               (dataset['name'], origin(dataset.get('source')))).fetchall()
    for options in subscriptions:
        watch = options['watch']
        scopes = {r[0]: r[1] for r in db.execute('''SELECT scope,MAX(day) FROM game_trend_points
                                                 WHERE watch=? GROUP BY scope''', (watch,))}
        grouped = defaultdict(list)
        for scope, day, value in observations(dataset['rows'], options):
            if scope in scopes:
                grouped[scope].append((scope, day, value))
        allowed = {tuple(json.loads(scope)[:-1]) for scope in scopes}
        for row in dataset['rows']:
            if row.get('relation') != 'related' or games.identity(row.get('seed_query', '')) != games.identity(options['query']):
                continue
            context = tuple(row.get(k, '') for k in DIMENSIONS[:-1])
            if context in allowed:
                db.execute('''INSERT INTO game_trend_related VALUES (?,?,?,?,?)
                           ON CONFLICT(watch,scope,query_key) DO UPDATE SET day=excluded.day,query=excluded.query
                           WHERE excluded.day>day''', (watch, json.dumps(context, ensure_ascii=False),
                           games.identity(row['query']), row['query'], row['date']))
        for scope, points in grouped.items():
            newest = scopes[scope]
            add_points(db, watch, points)
            # A repeated baseline creates no alert. A later correction can invalidate a visible alert.
            has_alert = db.execute('SELECT 1 FROM game_trend_alerts WHERE watch=? AND scope=?', (watch, scope)).fetchone()
            if has_alert or any(day > newest for _, day, _ in points):
                update_alert(db, watch, scope)


def follow(db, game):
    stored = db.execute('SELECT watch,enabled FROM game_trend_follows WHERE game=?', (game,)).fetchone()
    return dict(stored) if stored else None


def extra_rows(db, follow, options):
    rows = []
    for point in db.execute('SELECT scope,day,value,ambiguous FROM game_trend_points WHERE watch=?', (follow['watch'],)):
        row = dict(zip(DIMENSIONS, json.loads(point['scope'])))
        row.update(query=options['query'], date=point['day'], period_start='', relation='direct', seed_query='',
                   volume=None, interest=None)
        row[options['metric']] = point['value'] if not point['ambiguous'] else None
        row['ambiguous'] = bool(point['ambiguous'])
        rows.append(row)
    return rows


ACTIVE_ALERTS = '''FROM game_trend_alerts a JOIN game_trend_follows f ON f.watch=a.watch
                   JOIN games g ON g.id=f.game JOIN game_trend_views v ON v.game=f.game
                   WHERE a.reviewed=0 AND f.enabled=1 AND json_extract(g.body,'$.watched')=1'''


def unread_count(db):
    return db.execute('SELECT COUNT(*) ' + ACTIVE_ALERTS).fetchone()[0]


def alerts(db):
    count = unread_count(db)
    rows = db.execute('SELECT a.*,f.game,v.query,v.metric,json_extract(g.body,\'$.name\') AS name ' +
                      ACTIVE_ALERTS + ' ORDER BY a.latest DESC,f.game,a.scope LIMIT 30')
    return dict(total=count, items=[dict(dict(r), dimensions=dict(zip(DIMENSIONS, json.loads(r['scope'])))) for r in rows])


def acknowledge(db, raw):
    fields = ('watch', 'scope', 'previous', 'latest', 'before', 'after')
    if (not all(isinstance(raw.get(k), str) for k in fields[:4]) or
            not all(type(raw.get(k)) in (int, float) for k in fields[4:])):
        raise ValueError('Выберите уведомление о наблюдении.')
    db.execute('''UPDATE game_trend_alerts SET reviewed=1 WHERE watch=? AND scope=? AND previous=?
               AND latest=? AND before=? AND after=?''', tuple(raw[k] for k in fields))
