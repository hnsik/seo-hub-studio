"""Check the URL monitor and editorial tools in a disposable installed editor with local data only."""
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

    from uuid import uuid4
    from urllib.parse import urlencode
    title = 'Экскурсия по маякам'
    site = api('import-file', f'<h1>{title}</h1><p>Пешая прогулка по побережью.</p>'.encode())
    hero = next(row for row in site['blocks'] if row['kind'] == 'hero')
    url = 'https://walk.example/guide'
    site = api('save', dict(site, base='https://walk.example/', blocks=[hero,
        dict(id=uuid4().hex, kind='text', title='Описание маршрута', body='Тропа тропа идёт вдоль берега.'),
        dict(id=uuid4().hex, kind='sources', title='Источники', body='Городской справочник|' + url)]))
    site = api('page', dict(id=site['id'], revision=site['revision'], action='create',
                            slug='map', name='Карта побережья'))
    for label in ['Старый порт', 'Новый порт']:
        api('competitors/file?' + urlencode(dict(id=site['id'], url=url)), f'<h1>{label}</h1>'.encode())
    page = browser.new_page(viewport={'width': 1440, 'height': 1160})
    page.set_default_timeout(25000)
    page.goto(origin)
    page.locator('#projects').get_by_role('button', name=title, exact=True).click()
    page.get_by_role('button', name='Проверить индекс Google').click()
    panel = page.get_by_role('dialog', name='Индекс Google')
    expect(panel.get_by_text('Доступно для проверки — 2.', exact=False)).to_be_visible()
    panel.get_by_role('button', name='Выбрать доступные').click()
    expect(panel.get_by_text('Выбрано страниц — 2.', exact=False)).to_be_visible()
    if captures:
        panel.locator('.index-monitor').screenshot(path=captures / 'studio-guide-index-monitor.png')
    panel.get_by_role('button', name='Проверить выбранные').click()
    expect(panel.get_by_role('status')).to_contain_text('Введите OAuth-токен')
    page.keyboard.press('Escape')
    page.get_by_role('button', name='Аудит текста').click()
    panel = page.get_by_role('dialog', name='Аудит текста')
    panel.get_by_label('Категория замечания').select_option('language')
    expect(panel.get_by_text('Тропа тропа', exact=True)).to_be_visible()
    if captures:
        panel.screenshot(path=captures / 'studio-guide-language.png')
    panel.get_by_role('button', name='Открыть блок').click()
    page.get_by_role('button', name='Обновление контента').click()
    panel = page.get_by_role('dialog', name='Обновление контента')
    panel.get_by_role('button', name='Проверить контент').click()
    panel.get_by_text('Первоисточники · 1', exact=True).click()
    expect(panel.get_by_text('Загруженный HTML · Городской справочник', exact=False)).to_be_visible()
    if captures:
        panel.screenshot(path=captures / 'studio-guide-refresh.png')
    report = api('content-refresh', dict(id=site['id'], revision=site['revision']))
    assert report['sources'][0]['observations'][0]['changes'] == ['Текст', 'Заголовки разделов']
    assert report['revision'] == site['revision']
    page.close()
    print('Installed editorial tools passed. Page selection without OAuth, text navigation, two source snapshots, no edits.')


if __name__ == '__main__':
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel='chrome')
        verify(os.environ['STUDIO_TEST_ORIGIN'], browser)
        browser.close()
