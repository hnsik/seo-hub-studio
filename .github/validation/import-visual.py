"""Measure the installed editor's captured reference against its editable reconstruction."""
import json
import os
import sys
from playwright.sync_api import expect, sync_playwright

origin, url = sys.argv[1:]
with sync_playwright() as driver:
    browser = driver.chromium.launch(channel='chrome')
    page = browser.new_page()
    page.goto(origin, wait_until='domcontentloaded')
    page.get_by_role('button', name='Импорт HTML').click()
    page.get_by_label('Адрес публичной страницы').fill(url)
    page.get_by_label('Измерить оформление в браузере').check()
    page.get_by_role('button', name='Импортировать URL').click()
    page.wait_for_function('''() => {
        if (document.getElementById('dialog-title').textContent === 'Результат импорта') return true;
        const panel = document.getElementById('dialog-body');
        const submit = [...panel.querySelectorAll('button')].find(button => button.textContent === 'Импортировать URL');
        return submit && !submit.disabled && !!panel.querySelector('[role=status]')?.textContent;
    }''', timeout=90000)
    if page.locator('#dialog-title').inner_text() != 'Результат импорта':
        raise RuntimeError('Public URL import: ' + page.locator('#dialog-body [role=status]').inner_text())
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

        output = os.environ.get('STUDIO_VISUAL_RESULTS')
        if output:
            counts = captured.value.json()['difference']
            record = dict(url=url, width=width, height=height,
                          attempt=int(os.environ['STUDIO_VISUAL_ATTEMPT']),
                          different=counts['different'], total=counts['total'],
                          above16=counts['above16'], mean=counts['mean'])
            with open(output, 'a', encoding='utf-8') as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + '\n')
