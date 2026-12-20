"""Check the consolidated SEO report and its CSV filters in a disposable installed editor with local data only."""
import csv
import json
import os
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright


def verify(origin, browser, captures=None):
    def api(route, data):
        binary = isinstance(data, bytes)
        payload = data if binary else json.dumps(data).encode()
        request = Request(origin + '/api/' + route, data=payload, headers={
            'Origin': origin, 'X-Studio': '1', 'Content-Type': 'application/octet-stream' if binary else 'application/json'})
        with urlopen(request, timeout=40) as response:
            return json.load(response)

    title = 'Зимний маршрут по лесу'
    site = api('import-file', f'<h1>{title}</h1><p>Зимний маршрут по лесу, каток и прокат лыж.</p>'.encode())
    hero = next(row for row in site['blocks'] if row['kind'] == 'hero')
    site = api('save', dict(site, base='https://walk.example/', blocks=[hero]))
    site = api('page', dict(id=site['id'], revision=site['revision'], action='duplicate',
                            slug='winter', name='Лыжная трасса'))
    page = browser.new_page(viewport={'width': 1440, 'height': 1060}, accept_downloads=True)
    page.set_default_timeout(25000)
    page.goto(origin)
    page.locator('#projects').get_by_role('button', name=title, exact=True).click()
    page.get_by_role('button', name='Проверить весь сайт').click()
    page.get_by_role('button', name='Сводный отчёт SEO и CSV').click()
    panel = page.get_by_role('dialog', name='Сводный отчёт SEO')
    panel.get_by_label('Страница отчёта').select_option('winter.html')
    panel.get_by_label('Важность').select_option('warning')
    panel.get_by_label('Проверка или источник').fill('Повторяется заголовок')
    expect(panel.locator('article')).to_have_count(1)
    if captures:
        panel.screenshot(path=captures / 'studio-guide-seo-report.png')
    with page.expect_download() as downloaded:
        panel.get_by_role('button', name='Скачать выборку CSV').click()
    with downloaded.value.path().open(encoding='utf-8-sig', newline='') as stream:
        row, = list(csv.DictReader(stream))
    assert row['Страница'] == 'winter.html' and row['Важность'] == 'Предупреждения'
    assert 'Повторяется заголовок' in row['Результат']
    panel.get_by_role('button', name='Подготовить безопасные исправления').click()
    expect(page.get_by_role('dialog', name='Массовые исправления').get_by_label(title, exact=True)).to_be_checked()
    data = api('seo-report', dict(id=site['id'], revision=site['revision']))
    assert data['pages'] == ['index.html', 'winter.html'] and data['counts']['warning'] > 0
    assert len(data['rows']) == sum(data['counts'].values())
    page.close()
    print('Installed SEO report passed. Duplicate metadata, filtered CSV, selected repairs and unchanged version.')


if __name__ == '__main__':
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel='chrome')
        verify(os.environ['STUDIO_TEST_ORIGIN'], browser)
        browser.close()
