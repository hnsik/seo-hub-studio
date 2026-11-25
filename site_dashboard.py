"""Dashboard metrics from recorded project, finance and Google Search Console data."""
from datetime import date, timedelta
import json

from analytics import parse_date
import site_center

PERIODS = (7, 14, 30, 90, 180, 365)


def search_series(db, rec, start, end):
    rows = [dict(row) for row in db.execute('''SELECT day,clicks,impressions,position
        FROM analytics_daily WHERE project_id=? AND target=? AND day BETWEEN ? AND ? ORDER BY day''',
        (rec['project'], rec['target'], start, end))]
    for row in rows:
        row['ctr'] = 100 * row['clicks'] / row['impressions'] if row['clicks'] is not None and row['impressions'] else None
    impressions = sum(row['impressions'] or 0 for row in rows)
    clicks = sum(row['clicks'] or 0 for row in rows)
    weighted = [(row['position'], row['impressions']) for row in rows
                if row['position'] is not None and row['impressions']]
    weight = sum(count for _, count in weighted)
    summary = {
        'clicks': clicks if any(row['clicks'] is not None for row in rows) else None,
        'impressions': impressions if any(row['impressions'] is not None for row in rows) else None,
        'ctr': (100 * sum(row['clicks'] for row in rows if row['ctr'] is not None)
                / sum(row['impressions'] for row in rows if row['ctr'] is not None)
                if any(row['ctr'] is not None for row in rows) else None),
        'position': sum(value * count for value, count in weighted) / weight if weight else None,
    }
    return dict(rec, rows=rows, summary=summary)


def report(db, directory, options, today=None):
    span = options.get('period', 30)
    if type(span) is not int or span not in PERIODS:
        raise ValueError('Выберите поддерживаемый период отчёта.')
    given_end = options.get('end', '')
    end = parse_date(given_end) if given_end else (today or date.today())
    if end.toordinal() < span:
        raise ValueError('Недостаточный диапазон дат.')
    start = (end - timedelta(days=span - 1)).isoformat()
    end = end.isoformat()
    rows, summary = site_center.inventory(db, directory, options)
    names = {row['id']: row['name'] for row in rows}
    if not names:
        return dict(summary=summary, start=start, end=end, sources=[], series=None, finance=[], events=[],
                    indexed=None)
    placeholders = ','.join('?' for _ in names)
    ids = tuple(names)
    sources = [dict(project=row['project_id'], name=names[row['project_id']], target=row['target'], last=row['last'])
               for row in db.execute(f'''SELECT project_id,target,max(day) AS last FROM analytics_daily
                   WHERE project_id IN ({placeholders}) GROUP BY project_id,target ORDER BY last DESC,target,project_id''', ids)]
    key, property_id = options.get('series_project'), options.get('series_target')
    selected = next((record for record in sources if record['project'] == key and record['target'] == property_id),
                    sources[0] if sources else None)
    series = search_series(db, selected, start, end) if selected else None
    finances = []
    for row in db.execute(f"""SELECT currency,sum(CASE WHEN kind='cost' THEN amount ELSE 0 END) AS costs,
             sum(CASE WHEN kind='revenue' THEN amount ELSE 0 END) AS revenue
        FROM finance_entries WHERE project IN ({placeholders}) AND day BETWEEN ? AND ?
          AND kind IN ('cost','revenue') GROUP BY currency ORDER BY currency""", (*ids, start, end)):
        item = dict(row)
        item['roi'] = 100 * (item['revenue'] - item['costs']) / item['costs'] if item['costs'] else None
        finances.append(item)
    observations = {}
    for row in db.execute(f'''SELECT body FROM index_reports WHERE project_id IN ({placeholders})
                              ORDER BY created DESC,id DESC''', ids):
        saved = json.loads(row['body'])
        verdict = saved.get('report', {}).get('verdict')
        if saved.get('url') and verdict:
            observations.setdefault(saved['url'], verdict)
    events = [dict(row, name=names[row['project']]) for row in db.execute(f'''
        SELECT project,revision,action,occurred FROM project_activity WHERE project IN ({placeholders})
        ORDER BY occurred DESC,project,revision DESC LIMIT 10''', ids)]
    indexed = None if not observations else dict(passed=sum(value == 'PASS' for value in observations.values()),
                                                  checked=len(observations))
    return dict(summary=summary, start=start, end=end, sources=sources, series=series,
                finance=finances, indexed=indexed, events=events)
