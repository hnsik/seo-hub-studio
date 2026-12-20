"""Check URL-level CrUX values and offline performance in a disposable installed editor with local data only."""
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

    title = 'Северный парк'
    site = api('import-file', f'<h1>{title}</h1><p>Экотропа, смотровая площадка и доступный маршрут для прогулок</p>'.encode())
    hero = next(row for row in site['blocks'] if row['kind'] == 'hero')
    site = api('save', dict(site, base='https://walk.example/', blocks=[hero]))
    page = browser.new_page(viewport={'width': 1440, 'height': 1060}, accept_downloads=True)
    page.set_default_timeout(25000)
    page.goto(origin)
    def enter():
        page.locator('#projects').get_by_role('button', name=title, exact=True).click()
        page.get_by_role('button', name='Проверить весь сайт').click()
        page.get_by_role('button', name='Скорость и Core Web Vitals', exact=True).click()
        return page.get_by_role('dialog', name='Скорость и Core Web Vitals')

    panel = enter()
    expect(panel.get_by_role('status')).to_contain_text('0 из 30')
    payload = dict(record=dict(key=dict(url=site['base'], formFactor='PHONE'),
                   metrics=dict(largest_contentful_paint=dict(percentiles=dict(p75=2300)),
                                interaction_to_next_paint=dict(percentiles=dict(p75=295)),
                                cumulative_layout_shift=dict(percentiles=dict(p75='0.08'))),
                   collectionPeriod=dict(firstDate=dict(year=2026, month=7, day=1),
                                         lastDate=dict(year=2026, month=7, day=28))))
    panel.get_by_label('Ответ CrUX API').set_input_files(
        dict(name='crux.json', mimeType='application/json', buffer=json.dumps(payload).encode()))
    panel.get_by_role('button', name='Импортировать CrUX').click()
    expect(panel.get_by_text('295 мс', exact=True)).to_be_visible()
    expect(panel.get_by_text('Требует улучшения', exact=True)).to_be_visible()
    if captures:
        panel.screenshot(path=captures / 'studio-guide-vitals.png')
    panel.get_by_role('button', name='Измерить в браузере').click()
    expect(panel.get_by_role('status')).to_contain_text('2 из 30', timeout=55000)
    expect(panel.get_by_text('Без взаимодействий')).to_be_visible()
    expect(panel.get_by_text('Ошибки JavaScript · 0', exact=False)).to_be_visible()
    request = dict(id=site['id'], revision=site['revision'], action='history')
    measured, source = api('audit-performance', request)['history']
    assert measured['source'] == 'lab' and measured['width'] == 390 and measured['inp'] is None
    assert not measured['rejections'] and not measured['brokenScripts']
    assert source['source'] == 'crux' and source['inp'] == 295 and source['cls'] == 0.08
    page.reload()
    panel = enter()
    expect(panel.locator('details')).to_have_count(2)
    page.once('dialog', lambda prompt: prompt.accept())
    panel.get_by_role('button', name='Удалить замер').first.click()
    expect(panel.locator('details')).to_have_count(1)
    expect(panel.get_by_text('295 мс', exact=True)).to_be_visible()
    assert api('audit-performance', request)['history'] == [source]
    page.close()
    print('Installed performance passed. CrUX fixture, local page, script checks, reopening and removal.')


if __name__ == '__main__':
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel='chrome')
        verify(os.environ['STUDIO_TEST_ORIGIN'], browser)
        browser.close()
