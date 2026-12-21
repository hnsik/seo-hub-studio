"""Check a complete offline update at both Link Manager selection limits."""
import csv
from html.parser import HTMLParser
from io import BytesIO, StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import make_server
from backup import read_backup
import bulk_styles
import internal_links
import link_checks
from site_audit import check_site
from link_manager import apply_library, change_history, library, library_csv, plan
from pages import change_page
from presets import block, project
from render import export


class PageLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.urls.append(dict(attrs).get('href', ''))

    def handle_data(self, data):
        self.text.append(data.strip())


def check(condition, message):
    if not condition:
        raise ValueError(message)


def exercise(store):
    originals = {}
    for i in range(10):
        url = f'https://old.example/{i}/'
        lines = '\n'.join(f'Пункт {n}|{url}{n}' for n in range(4))
        site = store.create(project(f'Маршрут {i}', '', '#112233', '#223344', [
            block('hero', 'Маршруты', button='Перейти', url=url),
            block('links', 'Список', lines), block('footer', 'Контакты')]))
        originals[site['name']] = change_page(store, dict(
            id=site['id'], revision=site['revision'], action='duplicate', slug='route', name='Маршрут'))

    with store.connect() as db:
        pages = [library(db, dict(query='old.example', offset=n)) for n in (0, 40, 80)]
        check([len(p['items']) for p in pages] == [40, 40, 20], 'Pagination')
        selected = [dict(row, previous=row['url']) for page in pages for row in page['items']]
    notice = 'Партнёрская ссылка. Возможна комиссия.'
    target = 'https://new.example/guide?ref=1&utm_source=studio&utm_campaign=Day+trip#map'
    request = dict(selected=selected, url='https://new.example/guide?ref=1&utm_source=old#map',
                   tags={'utm_campaign': 'Day trip', 'utm_source': 'studio'}, partner=True, notice=notice)
    preview, _ = plan(store, request)
    check(preview['url'] == target and len(preview['projects']) == 10, 'Preview')
    for site in preview['projects']:
        check(len(site['changes']) == 10 and sorted(site['disclosures']) == ['index.html', 'route.html'],
              'Changes per project')
    result = apply_library(store, dict(request, confirmed=True, plan=preview['plan']))
    check(set(result['updated']) == {s['id'] for s in originals.values()}, 'Updated projects')
    with store.connect() as db:
        report = library_csv(db, dict(query='new.example', scope='utm'))
        rows = list(csv.DictReader(StringIO(report.decode('utf-8-sig'))))
        check(len(rows) == 100 and {row['Адрес'] for row in rows} == {target}, 'CSV after update')
        check(len(result['backups']) == 10 and {b['name'] for b in result['backups']} == set(originals),
              'Backup identities')
        for item in result['backups']:
            original = originals[item['name']]
            before, _, _ = read_backup(bulk_styles.read_backup(db, item['id']))
            check(all(before[key] == original[key] for key in ('blocks', 'pages')), 'Backup content')
            history = change_history(db, original['id'])['items']
            changes = [entry for entry in history if entry['revision'] == original['revision'] + 1]
            check(len(changes) == 10 and all(entry['after'][1] == target for entry in changes),
                  'Address history')
    for original in originals.values():
        current = store.get(original['id'])
        with ZipFile(BytesIO(export(current, store.assets))) as archive:
            for name in ('index.html', 'route.html'):
                page = PageLinks()
                page.feed(archive.read(name).decode())
                page.close()
                check(page.urls.count(target) == 5 and not any('old.example' in url for url in page.urls),
                      f'Exported links on {name}')
                check(page.text.count(notice) == 1, f'Single disclosure on {name}')
        restored = store.restore(original['id'], original['revision'], current['revision'])
        check(all(restored[key] == original[key] for key in ('blocks', 'pages')), 'Version restoration')
    with store.connect() as db:
        check(library(db, dict(query='old.example'))['total'] == 100, 'Restored library')
        check(library(db, dict(query='new.example'))['total'] == 0, 'Restored destinations')
    print('Passed 100 links in 10 projects, 20 exported pages, 10 backups and 10 restorations.')


def repair_local_links(store):
    base = 'https://trails.example/'
    site = project('Походы', 'Маршруты для прогулок', '#112233', '#223344',
                   [block('hero', 'Походы вокруг озера')])
    site['base'] = base
    site = store.create(site)

    def change(action, slug, name='', **options):
        return change_page(store, dict(id=site['id'], revision=site['revision'], action=action,
                                       slug=slug, name=name, **options))

    site = change('create', 'trail', 'Походы у озера')
    site = change('localize', 'en', 'English', language='en')
    site = change('create', 'draft', 'Черновик')
    site['pages'][-1]['noindex'] = True
    site = store.save(site['id'], site, site['revision'])
    check([entry['slug'] for entry in internal_links.suggestions(site, '')] == ['trail'],
          'Limit suggestions to related pages in the current language')
    site = internal_links.apply(store, dict(id=site['id'], revision=site['revision'], targets=['trail']))
    check(not internal_links.suggestions(site, ''), 'Avoid duplicate suggestions')
    site = change('remove', 'trail')
    site = change('create', 'lake', 'Походы возле озера')
    report = link_checks.run(store, dict(projects=[site]))['projects'][0]
    check(report['counts']['broken'] == 1 and report['findings'][0]['target'] == 'trail.html',
          'Broken destination after removing the page')
    check(any('trail.html' in f['message'] for f in check_site(site, store.assets)['findings']),
          'Site audit detects missing destination')
    with store.connect() as db:
        row, = library(db, dict(query='trail.html', scope='local'))['items']
    request = dict(selected=[dict(row, previous=row['url'])], url='lake.html')
    preview, _ = plan(store, request)
    apply_library(store, dict(request, confirmed=True, plan=preview['plan']))
    fixed = store.get(site['id'])
    report = link_checks.run(store, dict(projects=[fixed]))['projects'][0]
    check(not report['counts'].get('broken'), 'Broken links after correction')
    audit = check_site(fixed, store.assets)
    check(not any(f['level'] == 'error' for f in audit['findings']), 'Audit after correction')
    check(audit['indexing']['excluded'] == ['draft.html'], 'Noindex after correction')
    with ZipFile(BytesIO(export(fixed, store.assets))) as archive:
        html = archive.read('index.html').decode()
        check('href="lake.html"' in html and 'trail.html' not in html, 'New local target')
        check('hreflang="en"' in html and 'hreflang="x-default"' in html, 'Language alternatives')
        check(b'content="noindex"' in archive.read('draft.html'), 'Draft excluded from search')
        check(f'Sitemap: {base}sitemap.xml' in archive.read('robots.txt').decode(), 'Robots policy')
        tree = ElementTree.fromstring(archive.read('sitemap.xml'))
        check({node.text for node in tree.findall('.//{*}loc')} == {base, base + 'lake.html', base + 'en.html'},
              'Only indexable pages in sitemap')
    print('Repaired a deleted destination and checked links, site audit, noindex, robots, hreflang and sitemap.')


if __name__ == '__main__':
    with TemporaryDirectory() as root, make_server(root) as server:
        exercise(server.store)
        repair_local_links(server.store)
