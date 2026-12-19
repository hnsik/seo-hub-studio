"""Dashboard metrics from recorded project, finance and search analytics data."""
from datetime import UTC, date, datetime, timedelta
import json

import connection_diagnostics
from analytics import parse_date, PROVIDERS
from domain_expiration import REMINDER_DAYS
import site_center
from traffic_analytics import METRICS as TRAFFIC_METRICS

PERIODS = (7, 14, 30, 90, 180, 365)


def search_series(db, rec, start, end):
    rows = [dict(row) for row in db.execute('''SELECT day,clicks,impressions,position
        FROM analytics_daily WHERE project_id=? AND provider=? AND target=? AND device=?
          AND day BETWEEN ? AND ? ORDER BY day''',
        (rec['project'], rec['provider'], rec['target'], rec['device'], start, end))]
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


def traffic_series(db, source, start, end):
    rows = [dict(row) for row in db.execute('''SELECT day,
        max(CASE WHEN metric='organic_sessions' THEN amount END) AS organic_sessions,
        max(CASE WHEN metric='outbound_clicks' THEN amount END) AS outbound_clicks
        FROM traffic_daily WHERE project_id=? AND provider=? AND target=? AND day BETWEEN ? AND ?
        GROUP BY day ORDER BY day''',
        (source['project'], source['provider'], source['target'], start, end))]
    summary = {}
    for key in TRAFFIC_METRICS:
        values = [row[key] for row in rows if row[key] is not None]
        summary[key] = sum(values) if values else None
    return dict(source, rows=rows, summary=summary)


def report(db, directory, options, today=None):
    span = options.get('period', 30)
    if type(span) is not int or span not in PERIODS:
        raise ValueError('Выберите поддерживаемый период отчёта.')
    provider = options.get('search_provider', '')
    if not isinstance(provider, str) or (provider and provider not in PROVIDERS):
        raise ValueError('Выберите поддерживаемую поисковую систему.')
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
                    indexed=None, health=None, traffic_sources=[], traffic=None, connections=[], schedules=[],
                    registrations=[], publications=[], connection_checks=[])
    placeholders = ','.join('?' for _ in names)
    ids = tuple(names)
    sources = [dict(row, name=names[row['project']]) for row in db.execute(f'''
        SELECT project_id AS project,provider,target,device,max(day) AS last FROM analytics_daily
        WHERE project_id IN ({placeholders}) AND (?='' OR provider=?)
        GROUP BY project_id,provider,target,device
        ORDER BY last DESC,provider,target,project_id,device''', (*ids, provider, provider))]
    key = tuple(options.get('series_' + name, default) for name, default in
                (('project', ''), ('provider', 'google'), ('target', ''), ('device', '')))
    selected = next((record for record in sources if
                     (record['project'], record['provider'], record['target'], record['device']) == key),
                    sources[0] if sources else None)
    series = search_series(db, selected, start, end) if selected else None
    traffic_sources = [dict(row, name=names[row['project']]) for row in db.execute(f'''
        SELECT project_id AS project,provider,target,max(day) AS last FROM traffic_daily
        WHERE project_id IN ({placeholders}) GROUP BY project_id,provider,target
        ORDER BY last DESC,provider,target,project_id''', ids)]
    traffic_key = tuple(options.get('traffic_' + key) for key in ('project', 'provider', 'target'))
    traffic_source = next((item for item in traffic_sources
                           if (item['project'], item['provider'], item['target']) == traffic_key),
                          traffic_sources[0] if traffic_sources else None)
    traffic = traffic_series(db, traffic_source, start, end) if traffic_source else None
    connections = [dict(row, name=names[row['project']]) for row in db.execute(f'''
        SELECT project_id AS project,provider,target,attempted,status FROM analytics_connections
        WHERE project_id IN ({placeholders}) ORDER BY attempted DESC,provider,project_id''', ids)]
    schedules = [dict(row, name=names[row['project']]) for row in db.execute(f'''
        SELECT project_id AS project,url,next_at,coalesce(lease_until,0)>unixepoch('now') AS running
        FROM health_schedules WHERE enabled=1 AND project_id IN ({placeholders}) ORDER BY next_at,project_id''', ids)]
    clock = datetime.now(UTC)
    horizon = (clock + timedelta(days=max(REMINDER_DAYS))).isoformat()
    registrations = [dict(row, name=names[row['project']]) for row in db.execute(f'''
        SELECT project_id AS project,domain,expiration,checked,expiration<=? AS expired
        FROM domain_registrations WHERE project_id IN ({placeholders}) AND expiration<=?
        ORDER BY expiration,domain,project_id''', (clock.isoformat(), *ids, horizon))]
    publications = [dict(row, name=names[row['project']]) for row in db.execute(f'''
        SELECT studio_id AS project,provider,revision,due,state,
               json_extract(target,'$.target') AS target,json_extract(target,'$.mode') AS mode
        FROM scheduled_publications WHERE studio_id IN ({placeholders})
          AND state IN ('waiting','checking','sending') ORDER BY due,studio_id,id''', ids)]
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
                              ORDER BY created DESC,rowid DESC''', ids):
        saved = json.loads(row['body'])
        verdict = saved.get('report', {}).get('verdict')
        if saved.get('url') and verdict:
            observations.setdefault(saved['url'], verdict)
    health_checks = {}
    for row in db.execute(f'''SELECT body FROM health_reports WHERE project_id IN ({placeholders})
                              ORDER BY created DESC,rowid DESC''', ids):
        saved = json.loads(row['body'])
        if saved.get('requested'):
            health_checks.setdefault(saved['requested'], saved)
    health = None
    if health_checks:
        health = dict(checked=len(health_checks), errors=sum(
            bool(check.get('error') or check.get('tls_failed') or (check.get('http') or 0) >= 400)
            for check in health_checks.values()))
    events = [dict(row, name=names[row['project']]) for row in db.execute(f'''
        SELECT project,revision,action,occurred FROM project_activity WHERE project IN ({placeholders})
        ORDER BY occurred DESC,project,revision DESC LIMIT 10''', ids)]
    indexed = None if not observations else dict(passed=sum(value == 'PASS' for value in observations.values()),
                                                  checked=len(observations))
    return dict(summary=summary, start=start, end=end, sources=sources, series=series,
                finance=finances, indexed=indexed, health=health, events=events,
                traffic_sources=traffic_sources, traffic=traffic, connections=connections, schedules=schedules,
                registrations=registrations, publications=publications, connection_checks=connection_diagnostics.latest(db, names))
