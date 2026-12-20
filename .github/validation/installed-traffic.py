"""Check offline traffic analysis in a disposable installed editor with local data only."""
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

    title = 'Озёрные маршруты'
    site = api('import-file', f'<h1>{title}</h1><p>Пешеходный путеводитель</p>'.encode())
    hero = next(row for row in site['blocks'] if row['kind'] == 'hero')
    hero.update(button='Карта тропы', url='https://walk.example/trip?utm_source=map&utm_campaign=summer'
                '&utm_medium=referral&private=discard#trail')
    site = api('save', site)
    page = browser.new_page(viewport={'width': 1500, 'height': 1150}, accept_downloads=True)
    page.set_default_timeout(25000)
    page.goto(origin)

    def open_panel():
        page.locator('#projects').get_by_role('button', name=title, exact=True).click()
        expect(page.locator('#name')).to_have_text(title)
        page.get_by_role('button', name='Аналитика сайта', exact=True).click()
        page.get_by_role('button', name='Источники, просмотры и UTM', exact=True).click()
        return page.get_by_role('dialog', name='Источники, просмотры и UTM')

    panel = open_panel()
    group = panel.get_by_label('Группировка трафика')

    def import_csv(kind, content):
        group.select_option(kind)
        panel.get_by_label('Агрегированные данные CSV').set_input_files(
            dict(name='overview.csv', mimeType='text/csv', buffer=content.encode('utf-8-sig')))
        panel.get_by_role('button', name='Импортировать CSV').click()
        expect(panel.get_by_role('status')).to_contain_text('Сохранено групп')

    panel.get_by_label('Начало', exact=True).fill('2026-08-01')
    panel.get_by_label('Конец', exact=True).fill('2026-08-31')
    import_csv('source', 'sessionSource,sessionMedium,sessions,organic_sessions,views,outbound_clicks\n'
               'google,organic,1540,1540,3017,108\nyandex,organic,932,932,1900,74\n'
               'newsletter,email,405,0,621,37\ntrail-guide,referral,320,0,412,25')
    expect(panel.get_by_role('cell', name='newsletter')).to_be_visible()
    expect(panel.locator('.traffic-totals')).to_contain_text('244')
    if captures:
        panel.screenshot(path=captures / 'studio-guide-traffic.png')
    import_csv('outbound', 'utm_source,utm_medium,utm_campaign,utm_content,utm_term,outbound_clicks\n'
               'map,referral,summer,,,37\ncalendar,email,summer,,,18\n,,,,,9')
    expect(panel.get_by_role('cell', name='index.html')).to_be_visible()
    if captures:
        panel.screenshot(path=captures / 'studio-guide-campaign.png')
    page.reload()
    panel = open_panel()
    expect(panel.get_by_role('cell', name='index.html')).to_be_visible()
    history = panel.get_by_label('Сохранённые отчёты')
    expect(history.locator('option')).to_have_count(2)
    with page.expect_download() as download:
        panel.get_by_role('button', name='Скачать отчёт CSV').click()
    body = download.value.path().read_text(encoding='utf-8-sig')
    rows = list(csv.DictReader(StringIO(body)))
    assert len(rows) == 3 and 'walk.example' not in body and 'discard' not in body
    assert rows[0]['links'] == '1' and rows[0]['pages'] == 'index.html' and rows[0]['outbound_clicks'] == '37'
    assert rows[1]['links'] == '0' and not rows[2]['links']
    history.select_option(index=1)
    expect(panel.get_by_role('cell', name='newsletter')).to_be_visible()
    page.once('dialog', lambda prompt: prompt.accept())
    panel.get_by_role('button', name='Удалить отчёт').click()
    expect(panel.get_by_role('status')).to_contain_text('Отчёт удалён')
    expect(history.locator('option')).to_have_count(1)
    expect(panel.get_by_role('cell', name='index.html')).to_be_visible()
    page.close()
    print('Installed traffic passed. Source totals, UTM matches, private query omitted, CSV, history and removal.')


if __name__ == '__main__':
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel='chrome')
        verify(os.environ['STUDIO_TEST_ORIGIN'], browser)
        browser.close()
