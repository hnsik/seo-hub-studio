"""Verify cross-module evidence and profile transfer at the 31-page site limit."""
import csv
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / 'tests'))

from app import make_server
import index_diagnostics
import indexing
import internal_links
from pages import prepare_page
import performance_audit
from presets import block, project
from profile_archive import restore_archive, write_archive
from render import export
import seo_report
import site_health
from test_performance_audit import record


def require(condition, message):
    if not condition:
        raise ValueError(message)


def inspect(store, site):
    indexed = index_diagnostics.report(store, site)
    report = seo_report.build(store, site)
    require(len(report['pages']) == len(indexed['pages']) == 31, 'Missing page')
    require(sum(report['counts'].values()) == len(report['rows']), 'Wrong count')
    inp = [row for row in report['rows'] if row['title'] == 'INP · p75']
    require(len(inp) == 30 and len({row['page'] for row in inp}) == 30, 'Missing CrUX observation')
    require(all(row['message'].startswith('295 мс') for row in inp), 'Wrong field observation')
    lines = list(csv.DictReader(StringIO(index_diagnostics.export_csv(indexed).decode('utf-8-sig'))))
    errors = {row['Страница']: row['Наблюдение'] for row in lines if row['Код'] == 'http'}
    require(errors == {f'trail-{n}.html': 'HTTP 503.' for n in range(0, 30, 5)}, 'Wrong HTTP assignment')
    google = [row for row in lines if row['Код'] == 'google_status']
    require(len(google) == 30 and all(r['Наблюдение'] == 'PASS · Indexed' for r in google), 'Wrong inspection')
    require(store.get(site['id']) == site, 'Report changed project')
    return report['rows'], indexed, lines


def populate(store):
    draft = project('Lake map', '', '#102253', '#337ab7', [block('hero', 'Lake map'), block('footer', 'Contact')])
    draft['base'] = 'https://walk.example/'
    for n in range(30):
        prepare_page(draft, dict(action='create', name=f'Lake trail {n}', slug=f'trail-{n}'))
        draft['pages'][-1]['blocks'] = [block('hero', f'Lake trail {n}')]
    site = store.create(draft)
    for n in range(30):
        uri = f'https://walk.example/trail-{n}.html'
        with store.connect() as db:
            site_health.save(db, site['id'], dict(requested=uri, url=uri, http=503 if n % 5 == 0 else 200, findings=[]))
            indexing.save(db, site['id'], dict(url=uri, created=f'2026-11-{n + 1:02d}T10:00:00Z',
                                               report=dict(verdict='PASS', coverageState='Indexed')))
        performance_audit.run(store, dict(id=site['id'], revision=site['revision'], page=f'trail-{n}', action='crux',
                                          content=json.dumps(dict(record=record(uri)))))
    return site


def verify(folder):
    with make_server(folder / 'first') as server:
        store = server.store
        site = populate(store)
        before = inspect(store, site)[1]
        require(sum(p['reachable'] for p in before['pages']) == 1, 'Unexpected initial link')
        try:
            internal_links.apply(store, dict(id=site['id'], revision=site['revision'], manual=True,
                                             targets=[f'trail-{n}' for n in range(21)]))
        except ValueError:
            pass
        else:
            raise ValueError('Selection exceeded 20 pages')
        for count in (20, 10):
            picks = [p['slug'] for p in internal_links.suggestions(site, '')]
            require(len(picks) == count, 'Unexpected selection size')
            site = internal_links.apply(store, dict(id=site['id'], revision=site['revision'], targets=picks))
        require(not internal_links.suggestions(site, '', manual=True), 'Duplicate link offered')
        after = inspect(store, site)
        require(all(p['reachable'] for p in after[1]['pages']), 'Unreachable page')
        with ZipFile(BytesIO(export(site, store.assets))) as archive:
            require(not archive.testzip() and archive.read('sitemap.xml').count(b'<loc>') == 31, 'Wrong sitemap')
            html = archive.read('index.html')
            require(all(html.count(f'href="trail-{n}.html"'.encode()) == 1 for n in range(30)), 'Wrong links')
        backup = folder / 'profile.zip'
        write_archive(store.root, backup)
    with make_server(restore_archive(folder, backup)) as replica:
        require(after == inspect(replica.store, site), 'Reports changed after transfer')
    print(f'31 pages, 30 links in two rounds, 90 synthetic observations. '
          f'{len(after[0])} SEO results and {len(after[2])} CSV rows unchanged across profile ZIP.')


if __name__ == '__main__':
    with TemporaryDirectory() as root:
        verify(Path(root))
