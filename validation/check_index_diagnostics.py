"""Compare local diagnostics with the ZIP delivered for all built-in templates."""
from csv import DictReader
from io import BytesIO, StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import make_server
from backup import make_backup, restore_backup
import index_diagnostics
from pages import change_page
from presets import presets
from render import export


def require(condition, message):
    if not condition:
        raise ValueError(message)


def exercise(folder):
    total = 0
    with make_server(folder / 'original') as first, make_server(folder / 'restored') as second:
        for idx, template in enumerate(presets()):
            base = f'https://studio-{idx}.example/'
            site = first.store.create(dict(template, base=base))
            for slug in ('guide', 'draft'):
                site = change_page(first.store, dict(id=site['id'], revision=site['revision'],
                                                      action='create', slug=slug, name=slug.title()))
            site['pages'][-1]['noindex'] = True
            site = first.store.save(site['id'], site, site['revision'])
            folder_copy = make_backup(site, first.store.assets)
            saved = restore_backup(folder_copy, second.store)
            require(saved['base'] == '', 'Transfer should clear the old publish address')
            with ZipFile(BytesIO(export(saved, second.store.assets))) as private:
                require('sitemap.xml' not in private.namelist(), 'Unpublished project exported a sitemap')
            saved = second.store.save(saved['id'], dict(saved, base=base), saved['revision'])
            report = index_diagnostics.report(second.store, saved)
            with ZipFile(BytesIO(export(saved, second.store.assets))) as archive:
                require(archive.testzip() is None, 'Broken static site')
                files = {n: archive.read(n) for n in archive.namelist()}
                from_zip = index_diagnostics.analyze(saved, files)
                require(from_zip == report, 'Diagnostics diverged from the delivered ZIP')
                require((base + 'guide.html').encode() in files['sitemap.xml'], 'Missing guide')
                require(b'draft.html' not in files['sitemap.xml'], 'Draft leaked into sitemap')
                require(b'content="noindex"' in files['draft.html'], 'Draft is indexable')
                for row in report['pages']:
                    require(not [item for item in row['checks'] if item['kind'] == 'fact'],
                            f"Unexpected export finding on {site['name']} {row['page']}")
                    if row['enabled']:
                        require(row['sitemap'] and row['canonical'] == [row['url']], 'Incorrect SEO metadata')
                    total += 1
            rows = list(DictReader(StringIO(index_diagnostics.export_csv(report).decode('utf-8-sig'))))
            require({r['Страница'] for r in rows} == {r['page'] for r in report['pages']}, 'CSV omitted a page')
            require(second.store.get(saved['id']) == saved, 'Diagnostics changed project state')
    print(f'Compared {len(presets())} restored projects and {total} pages with ZIP, noindex, sitemap, '
          'canonical, script checks and CSV.')


if __name__ == '__main__':
    with TemporaryDirectory() as directory:
        exercise(Path(directory))
