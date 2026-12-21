"""Exercise the installed search archive and persistent competitor studies without external requests."""
import json
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright


def verify(origin, browser, captures=None):
    def api(route, data):
        binary = isinstance(data, bytes)
        request = Request(origin + '/api/' + route, data=data if binary else json.dumps(data).encode(),
            headers={'Origin': origin, 'X-Studio': '1',
                     'Content-Type': 'application/octet-stream' if binary else 'application/json'})
        with urlopen(request, timeout=70) as response:
            return json.load(response)

    title = 'Маяки Атлантики'
    site = api('import-file', f'<h1>{title}</h1><p>Морской маршрут.</p>'.encode())
    url = 'https://coast.example/route'
    for day, position in [('2026-11-10', 12), ('2026-12-10', 3)]:
        api('serp-archive/add', dict(id=site['id'], engine='google', query='маяки португалии', language='ru',
            geo='Португалия', device='mobile', day=day, source='Ручная выборка',
            results=f'1 | https://ads.example/ | ad | Реклама\n2 | https://sea.example/ | organic | У океана\n'
                    f'{position} | {url} | organic | Тропа вдоль берега'))
    ids = []
    for heading, price, color in [('К берегу', 14, '#15425e'), ('К маяку', 12, '#274d38')]:
        html = (f'<title>{heading}</title><style>h1{{color:{color}}}</style><h1>{heading}</h1>'
                f'<h2>Стоимость</h2><p>Билет на экскурсию стоит {price} EUR.</p>')
        result = api('competitors/file?' + urlencode(dict(id=site['id'], url=url, width=390)), html.encode())
        assert result['image'].get('width') == 390, result.get('image')
        ids.append(result['snapshot'])
    delta = api('competitors/compare', dict(id=site['id'], first=ids[0], second=ids[1]))
    assert delta['pixels']['above16'] > 0 and len(delta['sections']) == 3
    page = browser.new_page(viewport={'width': 1440, 'height': 1160}, accept_downloads=True)
    page.set_default_timeout(25000)
    page.goto(origin)
    page.locator('#projects').get_by_role('button', name=title, exact=True).click()
    page.get_by_role('button', name='Снимки выдачи', exact=True).click()
    panel = page.get_by_role('dialog')
    panel.get_by_text('Динамика доменов до 2026-12-10').click()
    panel.get_by_role('button', name='Построить отчёт').click()
    expect(panel.locator('.geo-table tbody tr').last.locator('td').nth(3)).to_have_text('9')
    if captures:
        panel.locator('.study-options').screenshot(path=captures / 'studio-guide-serp-period.png')
    page.get_by_role('button', name='Подготовить исследование URL').click()
    expect(panel.get_by_label('По одному URL на строку')).to_have_value('https://sea.example/\n' + url)
    panel.get_by_role('button', name='Сохранить очередь').click()
    expect(panel.get_by_role('status')).to_have_text('Проверено 0 из 2 · ошибок 0')
    page.reload()
    page.locator('#projects').get_by_role('button', name=title, exact=True).click()
    page.locator('#competitors').click()
    panel.get_by_text('Исследования · до 50 URL').click()
    expect(panel.get_by_label('Сохранённые исследования').locator('option')).to_contain_text('маяки португалии')
    panel.get_by_role('button', name='Открыть исследование').click()
    expect(panel.get_by_role('status')).to_have_text('Проверено 0 из 2 · ошибок 0')
    if captures:
        panel.locator('.study-options').last.screenshot(path=captures / 'studio-guide-study.png')
    with page.expect_download() as csv:
        panel.get_by_role('button', name='Скачать исследование CSV').click()
    rows = csv.value.path().read_text('utf-8-sig')
    assert 'маяки португалии' in rows and 'ads.example' not in rows
    panel.get_by_text('Исследования · до 50 URL').click()
    panel.get_by_label('Публичный URL для сравнения').fill(url)
    panel.get_by_role('button', name='История URL').click()
    panel.get_by_role('button', name='Показать различия').click()
    expect(panel.get_by_role('status')).to_contain_text('Оформление HTML и CSS')
    expect(panel.locator('.study-images img').first).to_have_js_property('naturalWidth', 390)
    expect(panel.locator('tbody tr').filter(has_text='Раздел · Стоимость')).to_contain_text('12 EUR')
    if captures:
        panel.screenshot(path=captures / 'studio-guide-study-changes.png')
    page.close()
    print('Installed study passed. SERP gain, no ads, queue after reload, CSV, two offline images and a changed price.')


if __name__ == '__main__':
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel='chrome')
        verify(os.environ['STUDIO_TEST_ORIGIN'], browser)
        browser.close()
