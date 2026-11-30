"""Measure the installed editor's captured reference against its editable reconstruction."""
import sys
from playwright.sync_api import expect, sync_playwright

port, url = sys.argv[1:]
with sync_playwright() as driver:
    editor = driver.chromium.connect_over_cdp(f'http://127.0.0.1:{port}', no_defaults=True)
    page = editor.contexts[0].pages[0]
    page.reload(wait_until='domcontentloaded')
    page.get_by_role('button', name='Импорт HTML').click()
    page.get_by_label('Адрес публичной страницы').fill(url)
    page.get_by_label('Измерить оформление в браузере').check()
    page.get_by_role('button', name='Импортировать URL').click()
    result = page.get_by_role('dialog', name='Результат импорта')
    result.get_by_role('button', name='Сравнить с исходным макетом').click(timeout=90000)
    live = page.get_by_role('dialog', name='Сравнение после импорта')
    live.get_by_label('Профиль', exact=True).select_option('390')
    images = page.get_by_role('dialog', name='PNG-снимки после импорта')
    for width, height in ((390, 844), (768, 1024), (1366, 900)):
        with page.expect_response('**/api/import-capture/screenshots', timeout=60000) as captured:
            if width == 390:
                live.get_by_role('button', name='Снять PNG для сравнения').click()
            else:
                images.get_by_label('Профиль снимков').select_option(str(width))
                images.get_by_role('button', name='Снять PNG выбранного профиля').click()
        if not captured.value.ok:
            raise RuntimeError(captured.value.text())
        images.get_by_label('Режим', exact=True).select_option('difference')
        expect(images.get_by_role('img', name='Различия снимков')).to_have_js_property('height', height)
        status = images.get_by_role('status')
        expect(status).to_contain_text('пикселей.')
        print(f'{width}x{height} {status.inner_text()}', flush=True)
