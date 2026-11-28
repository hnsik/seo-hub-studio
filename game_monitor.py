"""Inspect GEO observations bound explicitly to a saved game card."""
import games
import research
import trends

METRICS = ('volume', 'interest')
PAGE_SIZE = 30


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS game_trend_views (
        game TEXT PRIMARY KEY REFERENCES games(id), dataset TEXT NOT NULL REFERENCES research(id),
        query TEXT NOT NULL, metric TEXT NOT NULL, period INTEGER NOT NULL
    )''')


def settings(db, ident):
    stored = db.execute('SELECT * FROM game_trend_views WHERE game=?', (ident,)).fetchone()
    return dict(stored) if stored else None


def save(db, ident, data):
    game = games.lookup(db, ident)
    if not game['watched']:
        raise ValueError('Добавьте игру в список наблюдения.')
    dataset, query = data.get('dataset'), data.get('query')
    metric, period = data.get('metric'), data.get('period')
    if not isinstance(dataset, str) or not isinstance(query, str) or not 0 < len(query.strip()) <= 240:
        raise ValueError('Выберите исследование и укажите поисковый запрос.')
    if metric not in METRICS or type(period) is not int or period not in trends.PERIODS:
        raise ValueError('Выберите период и показатель интереса.')
    research.get_dataset(db, dataset)
    db.execute('''INSERT INTO game_trend_views VALUES (?,?,?,?,?) ON CONFLICT(game) DO UPDATE SET
                  dataset=excluded.dataset, query=excluded.query, metric=excluded.metric, period=excluded.period''',
               (ident, dataset, query.strip(), metric, period))


def report(db, ident, offset=0):
    game = games.lookup(db, ident)
    if not 0 <= offset <= 100_000:
        raise ValueError('Некорректная страница наблюдений.')
    options = settings(db, ident)
    if not options or not game['watched']:
        return dict(settings=options, datasets=research.list_datasets(db), report=None)
    dataset = research.get_dataset(db, options['dataset'])
    metric = options['metric']
    selected = games.identity(options['query'])
    own = [row for row in dataset['rows'] if games.identity(row['query']) == selected]
    comparison = trends.period_report(own, options)
    fields = (*trends.DIMENSIONS, 'date', 'period_start', 'interest_scale')
    ordered = sorted(own, key=lambda row: row['date'], reverse=True)
    history = [{**{key: row.get(key, '') for key in fields}, 'value': row[metric]}
               for row in ordered if row.get(metric) is not None]
    related = {}
    for row in sorted(dataset['rows'], key=lambda row: row['date'], reverse=True):
        if row.get('relation') == 'related' and games.identity(row.get('seed_query', '')) == selected:
            key = tuple(row[field] for field in trends.DIMENSIONS)
            related.setdefault(key, {field: row[field] for field in (*trends.DIMENSIONS, 'date')})
    changes = [row for row in comparison['items'] if row['direction'] != 'flat']
    return dict(settings=options, datasets=research.list_datasets(db), report=dict(
        windows=comparison['windows'], changes=changes, series_total=comparison['total'],
        history_total=len(history), history=history[offset:offset + PAGE_SIZE],
        related_total=len(related), related=list(related.values())[:PAGE_SIZE]))
