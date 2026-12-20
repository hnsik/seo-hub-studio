"""Check index diagnostics and contextual links in a disposable installed editor with local data only."""
import csv
from io import StringIO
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

    title = 'Пешие маршруты вокруг озера'
    site = api('import-file', f'<h1>{title}</h1><p>Маршрут вдоль озера</p>'.encode())
    hero = next(row for row in site['blocks'] if row['kind'] == 'hero')
    site = api('save', dict(site, base='https://walk.example/', blocks=[hero]))
    site = api('page', dict(id=site['id'], revision=site['revision'], action='create',
                            slug='map', name='Карта маршрута'))
    page = browser.new_page(viewport={'width': 1440, 'height': 1060}, accept_downloads=True)
    page.set_default_timeout(25000)
    page.goto(origin)
    page.locator('#projects').get_by_role('button', name=title, exact=True).click()
    page.get_by_role('button', name='Проверить весь сайт').click()
    page.get_by_role('button', name='Диагностика индексации').click()
    panel = page.get_by_role('dialog', name='Диагностика индексации')
    panel.get_by_label('Тип наблюдения').select_option('risk')
    panel.get_by_label('Название или URL').fill('map.html')
    expect(panel.get_by_text('В экспортированных страницах не найдены входящие ссылки.')).to_be_visible()
    if captures:
        panel.screenshot(path=captures / 'studio-guide-indexing.png')
    with page.expect_download() as download:
        panel.get_by_role('button', name='Скачать все наблюдения CSV').click()
    rows = list(csv.DictReader(StringIO(download.value.path().read_text(encoding='utf-8-sig'))))
    assert any(row['Код'] == 'unreachable' and row['Страница'] == 'map.html' for row in rows)
    assert {row['Страница'] for row in rows} == {'index.html', 'map.html'}
    page.keyboard.press('Escape')
    page.get_by_role('button', name='Внутренние ссылки', exact=True).click()
    choices = page.get_by_role('dialog', name='Внутренние ссылки')
    choices.locator('summary').filter(has_text='Выбрать вручную').click()
    choices.get_by_label('Карта маршрута').check()
    choices.get_by_role('button', name='Добавить выбранные ссылки').click()
    expect(choices).not_to_be_visible()
    context = dict(id=site['id'], revision=site['revision'] + 1)
    current = api('indexing/diagnostics', context)
    assert current['pages'][1]['contextual'] == ['index.html']
    assert not api('internal-links', dict(context, page='', manual=True))
    page.reload()
    page.locator('#projects').get_by_role('button', name=title, exact=True).click()
    page.get_by_role('button', name='Проверить индекс Google', exact=True).click()
    page.get_by_role('button', name='Диагностика индексации').click()
    panel.get_by_label('Название или URL').fill('map.html')
    expect(panel.get_by_text('Доступна с главной', exact=True)).to_be_visible()
    expect(panel.get_by_text('Входящие страницы · index.html', exact=False)).to_be_visible()
    panel.get_by_role('button', name='Открыть map.html').click()
    expect(panel).not_to_be_visible()
    page.close()
    print('Installed indexing passed. Unlinked page, CSV, navigation, link repair, revision and reopening.')


if __name__ == '__main__':
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel='chrome')
        verify(os.environ['STUDIO_TEST_ORIGIN'], browser)
        browser.close()
