"""Exercise all five CSV groupings, UTM comparisons, revisions and profile transfer offline."""
import csv
from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import analytics
from app import make_server
import link_manager
from presets import block, project
from profile_archive import DATABASE, restore_archive, write_archive
from storage import Store
import traffic_analytics
import traffic_segments as segments

DATES = dict(start='2026-08-01', end='2026-08-31')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def build_csv(kind):
    dimensions, metrics = segments.columns(kind)
    table = StringIO(newline='')
    writer = csv.writer(table)
    writer.writerow([*dimensions, *metrics])
    for number in range(1, 251):
        keys = [f'Group {number}', *[''] * (len(dimensions) - 1)]
        values = [number] if kind == 'outbound' else [number, number // 2, number * 3, number]
        writer.writerow([*keys, *values])
    return table.getvalue()


def load_reports(store, site):
    reports = {}
    with patch('analytics.request') as network:
        for group in segments.GROUPS:
            report = segments.load(dict(**DATES, provider='csv', group=group, content=build_csv(group)))
            result = segments.save(store, site, report)
            require(result['totals']['outbound_clicks'] == 31375, 'Click total')
            if group != 'outbound':
                require(result['totals']['views'] == 94125 and result['totals']['organic_sessions'] == 15625,
                        'Session or view total')
            reports[group] = result
        network.assert_not_called()

    def point(target, value):
        return dict(dimensionValues=[dict(value=target)], metricValues=[dict(value=str(value))])

    raw = 'https://destination.example/path?utm_source=Group+1&visitor=synthetic-private-query'
    rows = [point(raw, 17), point(raw + '&ref=extra', 5), point('https://other.example/', 3)]
    with patch('analytics.request', return_value=dict(reports=[dict(rows=rows)])):
        report = segments.load(dict(**DATES, provider='ga4', group='outbound', token='temporary-sample-key',
                                    target='10101'))
    result = segments.save(store, site, report)
    require(result['totals']['outbound_clicks'] == 25 and result['rows'][0]['outbound_clicks'] == 22,
            'Outbound aggregation')
    require(result['rows'][0]['links'] == 2 and result['rows'][1]['links'] is None,
            'Grouped tags and untagged links')
    require(result['unmatched'] == 1, 'A different campaign should not match')
    reports['ga4'] = result
    return reports


def previous_profile(profile):
    # A pre-segments profile contains the daily tables, but no aggregate history.
    store = Store(profile)
    ident = store.list()[0]['id']
    reports = [
        dict(**DATES, provider='ga4', target='10101', dimension='date', fetched='2026-09-01T12:00:00+00:00',
             rows=[dict(key='2026-08-24', organic_sessions=12, outbound_clicks=5)]),
        dict(**DATES, provider='google', target='sc-domain:example.org', dimension='date',
             fetched='2026-09-01T12:00:00+00:00',
             rows=[dict(key='2026-08-24', impressions=200, clicks=10, ctr=5.0, position=7.5)])]
    with store.connect() as db:
        analytics.create_tables(db)
        traffic_analytics.create_tables(db)
        traffic_analytics.save_report(db, ident, reports[0])
        analytics.save_report(db, ident, reports[1])
        require(not db.execute("SELECT 1 FROM sqlite_master WHERE name='traffic_segments'").fetchone(),
                'Test profile already has traffic groups')
    return ident, reports


def check_daily(store, ident, expected):
    with store.connect() as db:
        require(analytics.saved_reports(db, ident) == expected, 'Existing provider report changed')
        require(analytics.latest_daily(db, ident)['rows'][0]['clicks'] == 10, 'Search history changed')
        metrics = dict(db.execute('SELECT metric,amount FROM traffic_daily WHERE project_id=?', (ident,)))
        require(metrics == {'organic_sessions': 12, 'outbound_clicks': 5}, 'Daily traffic changed')


def check(root):
    profile = root / 'original'
    archive = root / 'profile.zip'
    previous, legacy_reports = previous_profile(profile)
    with make_server(profile) as server:
        store = server.store
        address = 'https://walk.example/?utm_source=Group+1'
        other = 'https://walk.example/?utm_source=Group+2'
        check_daily(store, previous, legacy_reports)
        existing = store.get(previous)
        country = segments.load(dict(**DATES, provider='csv', group='country', content=build_csv('country')))
        segments.save(store, existing, country)
        check_daily(store, previous, legacy_reports)
        site = store.create(project('Trail guide', '', '#112233', '#223344', [
            block('hero', 'Walks', button='Details', url=address),
            block('links', 'Guide', 'Map|' + address + '\nLake|' + other)]))
        reports = load_reports(store, site)
        write_archive(profile, archive)
    with ZipFile(archive) as backup:
        raw = backup.read(DATABASE)
        for private in [b'temporary-sample-key', b'synthetic-private-query', b'destination.example']:
            require(private not in raw, 'A provider credential or click URL was persisted')
    with make_server(restore_archive(root, archive)) as restored:
        store = restored.store
        check_daily(store, previous, legacy_reports)
        with store.connect() as db:
            require(segments.saved(db, store.get(previous), country['id']) == country, 'Lost country report')
        original = store.get(site['id'])
        require(original == site, 'The report changed the site or its revision')
        with store.connect() as db:
            require(len(segments.history(db, original['id'])) == 6, 'Unexpected report history size')
            for group, expected in reports.items():
                data = segments.saved(db, original, expected['id'])
                require(data == expected, 'Report changed after profile transfer')
                payload = segments.csv_data(data['group'], data).decode('utf-8-sig')
                rows = list(csv.DictReader(StringIO(payload)))
                require(len(rows) == (2 if group == 'ga4' else 250), 'Spreadsheet length')
                require(sum(int(r['outbound_clicks']) for r in rows) == data['totals']['outbound_clicks'],
                        'Spreadsheet count')
            picks = link_manager.library(db, dict(query='Group+1'))['items']
        require(len(picks) == 2, 'Wrong library matches')
        request = dict(url=other, selected=[dict(item, previous=item['url']) for item in picks])
        preview, _ = link_manager.plan(store, request)
        link_manager.apply_library(store, dict(request, confirmed=True, plan=preview['plan']))
        updated = store.get(site['id'])
        with store.connect() as db:
            data = segments.saved(db, updated, reports['ga4']['id'])
            require(data['totals'] == reports['ga4']['totals'] and data['rows'][0]['links'] == 0
                    and data['unmatched'] == 3, 'Changed addresses should affect matches only')
        reverted = store.restore(original['id'], original['revision'], updated['revision'])
        with store.connect() as db:
            data = segments.saved(db, reverted, reports['ga4']['id'])
        require(data['rows'] == reports['ga4']['rows'] and data['revision'] == reverted['revision'],
                'Restored link matches')
    print('Legacy daily traffic and search unchanged after migration and profile transfer.')
    print('Passed five CSV reports of 250 groups, one mock GA4 report, profile ZIP, six exports, '
          'private data checks, link changes and rollback.')


if __name__ == '__main__':
    with TemporaryDirectory() as folder:
        check(Path(folder))
