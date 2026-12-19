"""Verify offline ZIPs from every site creation path and a mobile-only style edit."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import make_server
from backup import make_backup, restore_backup
from import_capture import prepare_capture
from import_measurements import collect
from pages import change_page
from presets import presets
import site_wizard as wizard
from storage import Store
from validation.check_exports import LAYOUT, SCREENS, offline_page
from validation.compare_imports import EXAMPLES


def require(value, reason):
    if not value:
        raise ValueError(reason)


def candidates(store):
    for item in presets():
        yield 'starter', store.create(item)
    with patch('importer.fetch_resource', side_effect=AssertionError('Unexpected network request')):
        for name, raw in EXAMPLES.items():
            capture = prepare_capture({}, store.assets, raw, '', {})
            item, _ = capture.prepare_project(store.assets, collect(capture))
            yield 'import/' + name, store.create(item)
    initial = store.create(presets()[0])
    added = change_page(store, dict(id=initial['id'], revision=initial['revision'], action='create',
                                    slug='guide', name='Как спланировать прогулку с детьми'))
    yield 'added page', added
    sections = {'micro': 'Дорога|Грунтовая тропа',
                'multi': 'en|Visitor guide|The path to the museum\nfr|Guide du musée|Le chemin du musée',
                'portal': 'Архив|Старые карты\nРека|Тропа вдоль набережной'}
    generated = dict(summary='На пути к музею', body='От моста идите вдоль реки до входа в музей.')
    for provider in ['local', 'openai']:
        for i, kind in enumerate(wizard.KINDS):
            brief = dict(topic='Музеи', name='Маршруты выходного дня', geo='ru', lang='ru',
                         engine='google', kind=kind, template=i, blocks=list(wizard.BLOCKS),
                         summary='Пешеходная экскурсия', body='Прогулка вдоль реки',
                         sections=sections.get(kind, ''), image='avia.webp', alt='Тестовый баннер',
                         facts='Маршрут|Берег реки', faq='Где начало?|У моста', steps='Мост\nМузей')
            request = dict(brief=brief, provider=provider)
            if provider != 'local':
                request.update(model='fixture', key='test-only', billing=initial['id'], confirmed=True)
            with patch('ai_content.generate', return_value=json.dumps(generated)) as model:
                draft = wizard.prepare(store, request)
                require(model.call_count == int(provider != 'local'), 'Wrong wizard generation path')
            site = wizard.create(store, dict(draft=draft['id'], confirmed=True))
            body = brief['body'] if provider == 'local' else generated['body']
            require(any(item['body'] == body for item in site['blocks']), 'Wizard content missing')
            yield f'wizard/{provider}/{kind}', site


# Tablet portrait and landscape form one pair in SCREENS. Exercise the custom
# size, both sides of each breakpoint and all required portrait/landscape pairs.
SIZES = [(w, h) for pair in [*SCREENS, (347, 811)] for w, h in (pair, pair[::-1])]
SIZES += [(w, 850) for w in (599, 600, 1023, 1024)]


def measure(page, width, height):
    page.set_viewport_size(dict(width=width, height=height))
    data = page.evaluate(LAYOUT)
    require((data['width'], data['height']) == (width, height) and data['overflow'] <= 1 and
            data['headings'] == 1 and not data['missing'] and not data['duplicates'],
            f'{page.url} at {width}x{height}: {data}')
    geometry = page.locator('h1').evaluate("""node => {
        const {x,y,width,height} = node.getBoundingClientRect()
        return {x,y,width,height,size:getComputedStyle(node).fontSize}
    }""")
    require(geometry['x'] >= -1 and geometry['x'] + geometry['width'] <= width + 1 and geometry['height'] > 0,
            f'Heading outside the viewport at {width}x{height}: {geometry}')
    return geometry


def verify_pages(browser, site, assets):
    count = 0
    with offline_page(browser, site, assets, is_mobile=True, has_touch=True,
                      viewport={'width': 320, 'height': 568}) as page:
        for part in [site, *site.get('pages', [])]:
            if part.get('slug'):
                page.goto('https://offline.example/' + part['slug'] + '.html')
            require('width=device-width' in page.locator('meta[name=viewport]').get_attribute('content'),
                    'Missing device viewport')
            for width, height in SIZES:
                measure(page, width, height)
            count += 1
    return count


def check_style_isolation(browser, site, store):
    widths = [320, 390, 599, 600, 768, 1023, 1024, 1366, 1920]

    def read(current):
        with offline_page(browser, current, store.assets) as page:
            page.goto('https://offline.example/guide.html')
            return {w: measure(page, w, 840) for w in widths}

    before = read(site)
    hero = next(b for b in site['pages'][0]['blocks'] if b['kind'] == 'hero')
    hero.setdefault('layout', {}).setdefault('mobile', {}).update(heading_size=28, padding=18)
    changed = store.save(site['id'], site, site['revision'])
    after = read(Store(store.root).get(changed['id']))
    for w in widths:
        if w <= 599:
            require(after[w]['size'] == '28px' and before[w]['size'] != '28px', f'Missing phone edit at {w}')
        else:
            require(before[w] == after[w], f'Mobile edit leaked to {w}px')
    restored = store.restore(site['id'], site['revision'], changed['revision'])
    require(read(restored) == before, 'Rollback changed the heading geometry')


def verify(root):
    with make_server(root / 'source') as server:
        # Measurement uses a separate synchronous browser. Finish imports before starting Playwright here.
        projects = list(candidates(server.store))
        target = Store(root / 'restored')
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            try:
                pages = 0
                for index, (origin, site) in enumerate(projects, start=1):
                    saved = restore_backup(make_backup(site, server.store.assets), target)
                    current = Store(target.root).get(saved['id'])
                    try:
                        pages += verify_pages(browser, current, target.assets)
                        print(f'{index}/{len(projects)} {origin}: {pages} pages verified', flush=True)
                        if origin == 'added page':
                            check_style_isolation(browser, current, target)
                    except Exception as exc:
                        raise RuntimeError(f"{origin}: {site['name']}") from exc
                require(len(projects) == 27 and pages == 38, 'Unexpected set of test sites')
                print(f'{len(projects)} sites, {pages} pages, {len(SIZES)*pages} ZIP layouts in Chromium {browser.version}.')
                print('Mobile-only heading settings, desktop isolation and rollback verified at nine widths.')
            finally:
                browser.close()


if __name__ == '__main__':
    with TemporaryDirectory() as folder:
        verify(Path(folder))
