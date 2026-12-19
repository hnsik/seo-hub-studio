"""Build the complete block catalog through the UI and transfer it between two test profiles."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import make_server
import components
from presets import TYPES, block, project
import user_templates
from validation.check_exports import offline_page


def require(condition, message):
    if not condition:
        raise ValueError(message)


def edit_catalog(page, server):
    store = server.store
    starter = store.create(project('Catalog', '', '#112233', '#117766', [block('text', 'Start')]))
    page.goto(f'http://127.0.0.1:{server.server_port}')
    page.locator('#projects').get_by_role('button', name='Catalog', exact=True).click()
    expect(page.locator('#name')).to_have_text('Catalog')
    picker = page.get_by_label('Тип блока', exact=True)
    expect(picker.locator('option')).to_have_count(len(TYPES))
    tree = page.locator('#blocks button')
    for index, (kind, label) in enumerate(TYPES.items(), start=2):
        picker.select_option(kind)
        page.locator('#add').click()
        expect(tree).to_have_count(index)
        expect(page.locator('#blocks button[aria-current=true]')).to_contain_text(label)
        if kind in ('spacer', 'divider'):
            page.locator('[data-tab=responsive]').click()
            page.get_by_role('combobox', name='Устройство', exact=True).select_option('mobile')
            page.get_by_label('Вертикальный отступ, px', exact=True).fill('27')
        elif kind == 'mobile_cta':
            page.get_by_label('Текст кнопки', exact=True).fill('Overview')
            page.get_by_label('Ссылка кнопки', exact=True).fill('index.html')
        else:
            page.get_by_label('Заголовок блока', exact=True).fill('Edited ' + kind)
        if kind in ('image', 'video'):
            asset = 'web/assets/crash.webp' if kind == 'image' else 'tests/fixtures/background-sample.mp4'
            page.get_by_label('Загрузить медиа', exact=True).set_input_files(ROOT / asset)
            expect(page.get_by_role('button', name='Убрать медиа', exact=True)).to_be_visible()
        if kind == 'header':
            page.get_by_label('Подпись под названием', exact=True).fill('Shared subtitle')
    page.get_by_role('button', name='Сохранить', exact=True).click()
    expect(page.locator('#status')).to_have_text('✓ Сохранено')
    site = store.get(starter['id'])
    blocks = site['blocks'][1:]
    require([item['kind'] for item in blocks] == list(TYPES), 'Catalog changed after save')
    for item in blocks:
        kind = item['kind']
        if kind in ('spacer', 'divider'):
            require(item['layout']['mobile']['padding'] == 27, 'Missing mobile spacing')
        elif kind == 'mobile_cta':
            require(item['button'] == 'Overview' and item['url'] == 'index.html', 'Missing mobile action')
        else:
            require(item['title'] == 'Edited ' + kind, f'Lost edit in {kind}')
    print(f'{len(blocks)} block types added and edited via the UI.')
    page.reload()
    page.locator('#projects').get_by_role('button', name='Catalog', exact=True).click()
    expect(tree).to_have_count(len(blocks) + 1)
    tree.nth(1).click()
    expect(page.get_by_label('Подпись под названием')).to_have_value('Shared subtitle')
    page.locator('#components').click()
    dialog = page.get_by_role('dialog', name='Мои компоненты')
    dialog.get_by_label('Название компонента', exact=True).fill('Reusable header')
    dialog.get_by_role('button', name='Сохранить выбранный блок').click()
    expect(dialog.get_by_role('status')).to_have_text('Компонент сохранён.')
    dialog.get_by_role('button', name='Вставить компонент').click()
    expect(tree).to_have_count(len(blocks) + 2)
    with store.connect() as db:
        inserted = store.get(site['id'])
        duplicate = inserted['blocks'][-1]
        require(duplicate['id'] != blocks[0]['id'] and dict(duplicate, id=blocks[0]['id']) == blocks[0],
                'Reused component lost fields or retained an ID')
        for item in blocks:
            entry = components.save(db, site, dict(name=item['kind'], block=item['id']))
            copy = components.instantiate(db, entry['id'])
            require(copy['id'] != item['id'] and dict(copy, id=item['id']) == item, 'Copy changed ' + item['kind'])
    page.get_by_label('Подпись под названием').fill('Independent subtitle')
    page.get_by_role('button', name='Переместить выше').click()
    page.locator('#editor-undo').click()
    page.locator('#editor-redo').click()
    page.get_by_role('button', name='Сохранить', exact=True).click()
    expect(page.locator('#status')).to_have_text('✓ Сохранено')
    final = store.get(site['id'])
    require(final['blocks'][1]['tagline'] == 'Shared subtitle' and
            final['blocks'][-2] == dict(duplicate, tagline='Independent subtitle'), 'Edit or reorder failed')
    page.get_by_role('button', name='Мои шаблоны', exact=True).click()
    library = page.get_by_role('dialog', name='Мои шаблоны')
    library.get_by_label('Название шаблона', exact=True).fill('Complete library')
    library.get_by_role('button', name='Сохранить текущий проект как шаблон').click()
    expect(library.get_by_role('status')).to_have_text('Шаблон сохранён.')
    with page.expect_download() as download:
        library.get_by_role('link', name='Скачать ZIP библиотеки').click()
    path = Path(download.value.path())
    with ZipFile(path) as archive:
        require(archive.testzip() is None, 'Broken template library')
    restored = store.restore(site['id'], site['revision'], final['revision'])
    require(restored['blocks'] == site['blocks'], 'Version restore changed the original blocks')
    return path.read_bytes(), final


def verify(browser, root):
    with make_server(root / 'source') as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        page = browser.new_page(viewport={'width': 1440, 'height': 960})
        errors = []
        page.on('pageerror', lambda exc: errors.append(str(exc)))
        try:
            payload, original = edit_catalog(page, server)
            require(not errors, errors)
        finally:
            page.close()
            server.shutdown()
            worker.join(timeout=5)
    with make_server(root / 'target') as target:
        store = target.store
        require(user_templates.import_library(payload, store) == 1, 'Invalid template count')
        with store.connect() as db:
            template, = user_templates.listing(db)
            snapshot = user_templates.read(db, template['id'], 'Transferred catalog')
        site = store.create(snapshot)
        require(site['blocks'] == original['blocks'] and site['id'] != original['id'], 'Transfer changed blocks')
        wanted = [item['id'] for item in site['blocks']]
        for width in (390, 768, 1366):
            with offline_page(browser, site, store.assets, viewport={'width': width, 'height': 900}) as page:
                found = page.locator('[data-block]').evaluate_all('nodes => nodes.map(n => n.dataset.block)')
                missing = [b['kind'] for b in site['blocks'] if b['id'] not in found]
                require(sorted(found) == sorted(wanted), f'Export at {width} px: {len(found)} nodes, missing {missing}')
                expect(page.locator('header small')).to_have_text(['Shared subtitle', 'Independent subtitle'])
    print('Reusable copies, history restore and template ZIP transfer verified on three screen sizes.')


if __name__ == '__main__':
    with TemporaryDirectory() as folder, sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
        try:
            verify(browser, Path(folder))
        finally:
            browser.close()
