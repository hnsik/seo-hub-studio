"""Cross-check the consolidated report against exported pages and a safe, reversible edit."""
from io import BytesIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import make_server
from backup import make_backup, restore_backup, read_backup
import bulk_styles
from storage import clean
import bulk_updates
import link_checks
from pages import change_page
from presets import block, presets, project
from render import export
import seo_report
from storage import Conflict


def require(ok, label):
    if not ok:
        raise ValueError(label)


def context(site):
    return dict(id=site['id'], revision=site['revision'])


def templates(source, target):
    total_pages = 0
    total_rows = 0
    for i, template in enumerate(presets()):
        original = source.create(template)
        site = restore_backup(make_backup(original, source.assets), target)
        site = target.save(site['id'], dict(site, base=f'https://park-{i}.example/'), site['revision'])
        for slug, language in [('guide-fr', 'fr'), ('guide-de', 'de')]:
            if language == site['lang']:
                language = 'it'
            site = change_page(target, dict(context(site), action='localize', name=slug,
                                             language=language, slug=slug))
        link_checks.run(target, dict(projects=[context(site)]))
        result = seo_report.build(target, context(site))
        require(result['revision'] == site['revision'], 'Wrong report revision')
        require(sum(result['counts'].values()) == len(result['rows']), 'Count mismatch')
        languages = [r for r in result['rows'] if r['title'] == 'Hreflang']
        require(len(languages) == 3 and all(r['level'] == 'pass' for r in languages), 'Locale check')
        with ZipFile(BytesIO(export(site, target.assets))) as archive:
            for name in result['pages']:
                data = archive.read(name)
                require(data.count(b'hreflang=') == 4, 'Incomplete alternate links in HTML')
                require(b'<h1' in data, 'Missing H1')
                total_pages += 1
        total_rows += len(result['rows'])
        require(target.get(site['id']) == site, 'Reporting should not edit a project')
    print(f'SEO reports for {len(presets())} restored templates, {total_pages} pages, {total_rows} observations.')


def repair(store):
    site = store.create(dict(project('Guide', '', '#123456', '#ffffff', [
        block('hero', body='Find the summer walks by the lake.'),
        block('links', body='Home|https://walk.example/\nTrail|https://elsewhere.example/route')
    ]), base='https://walk.example/', title='', description=''))
    old = seo_report.build(store, context(site))
    rule = dict(projects=[context(site)], mode='technical', rules=['metadata', 'links'])
    require(old['counts']['error'] > 0, 'Missing title was not flagged')
    require(bulk_updates.preview(store, rule)[0]['count'] == 4, 'Unexpected safe edits')
    require(store.get(site['id']) == site, 'Preview changed the project')
    saved, = bulk_updates.apply(store, rule)
    with store.connect() as db:
        backup = bulk_styles.read_backup(db, saved['id'])
    previous, _, _ = read_backup(backup)
    require(previous == clean(site) and saved['revision'] == site['revision'], 'Incorrect pre-edit backup')
    after = store.get(site['id'])
    require('https://elsewhere.example/route' in after['blocks'][1]['body'], 'External address changed')
    checked = seo_report.build(store, context(after))
    require(checked['counts']['error'] == 0, 'Remaining critical errors after safe repairs')
    try:
        seo_report.build(store, context(site))
    except Conflict:
        pass
    else:
        raise ValueError('Obsolete revision accepted')
    restored = store.restore(site['id'], site['revision'], after['revision'])
    require(seo_report.build(store, context(restored))['rows'] == old['rows'], 'Report changed after rollback')
    print('Preview, pre-edit backup, confirmed edits, fresh report, stale revision and rollback verified.')


if __name__ == '__main__':
    with TemporaryDirectory() as root, make_server(Path(root)/'from') as a, make_server(Path(root)/'to') as b:
        with patch('link_checks.public_status') as network:
            templates(a.store, b.store)
            repair(b.store)
            network.assert_not_called()
