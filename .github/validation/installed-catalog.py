"""Exercise the packaged importer, CSV inventory and file references on an isolated test profile."""
import csv
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

SAMPLE = """<!DOCTYPE html><html lang="ru"><head><style>
body{margin:0}header{display:flex;align-items:center;padding-inline:20px;min-height:72px;background:#142c3c}
.brand{font-size:24px;line-height:1.1;font-weight:800;color:white}
.brand small{display:block;margin-top:4px;font-size:14px;font-weight:400;color:#d3eee0}
section{padding:26px 0 26px 10%;background:#f4faee;color:#173746}
h1,p{width:50vw;margin:0}p{font-size:18px}
.cta{display:block;margin-top:20px;background:#13664e;color:white;height:50px;width:180px;border-radius:12px}
@media(max-width:599px){.brand small{font-size:12px}header nav{display:none}h1,p,.cta{width:80vw}}
</style></head><body><header><a href="/" class="brand">На тропе<small>Маршруты выходного дня</small></a>
<nav><a href="#map">Карта</a></nav></header>
<section><h1>Прогулки у воды</h1><p>Маршрут вдоль реки до старого моста.</p>
<a href="#map" class="cta">Открыть карту</a></section>
<h2 id="map">Карта прогулки</h2></body></html>"""


def verify(origin, browser, captures=None):
    def api(action, data=None):
        if data is None:
            raw = None
        elif isinstance(data, bytes):
            raw = data
        else:
            raw = json.dumps(data).encode()
        request = Request(origin + '/api/' + action, data=raw,
                          headers={'Origin': origin, 'X-Studio': '1', 'Content-Type':
                                   'application/octet-stream' if isinstance(data, bytes) else 'application/json'})
        with urlopen(request, timeout=30) as response:
            return json.load(response)

    page = browser.new_page(viewport={'width': 1512, 'height': 1050}, accept_downloads=True)
    page.goto(origin)
    page.get_by_role('button', name='Импорт HTML').click()
    page.get_by_label('Локальный HTML-файл').set_input_files({
        'name': 'routes.html', 'mimeType': 'text/html', 'buffer': SAMPLE.encode()})
    page.get_by_label('Измерить оформление в браузере').check()
    page.get_by_role('button', name='Импортировать файл').click()
    page.get_by_role('dialog', name='Результат импорта').get_by_role('button', name='Закрыть', exact=True).click()
    page.get_by_role('button', name='Смартфон', exact=True).click()
    frame = page.frame_locator('#preview')
    expect(frame.locator('header strong')).to_have_text('На тропе')
    expect(frame.locator('header nav')).to_be_hidden()
    expect(frame.locator('small')).to_have_css('font-size', '12px')
    if captures:
        frame.locator('header').screenshot(path=captures / 'studio-guide-header.png')
    page.get_by_role('button', name='Править в предпросмотре').click()
    frame.locator('header small').click()
    control = frame.get_by_label('Подпись шапки в предпросмотре')
    control.fill('Однодневные маршруты')
    control.press('Enter')
    expect(page.get_by_label('Подпись под названием')).to_have_value('Однодневные маршруты')
    expect(page.locator('#status')).to_have_text('✓ Сохранено')
    page.get_by_role('button', name='Править в предпросмотре').click()
    page.get_by_role('button', name='Адаптивность', exact=True).click()
    page.get_by_text('Оформление блока', exact=True).click()
    page.get_by_text('Название и подпись в шапке', exact=True).click()
    page.get_by_label('Размер подписи, px').fill('15')
    expect(frame.locator('header small')).to_have_css('font-size', '15px')
    expect(page.locator('#status')).to_have_text('✓ Сохранено')
    if captures:
        page.get_by_text('Название и подпись в шапке', exact=True).locator('..').screenshot(
            path=captures / 'studio-guide-header-fields.png')
        frame.locator('.hero').screenshot(path=captures / 'studio-guide-banner.png')
    ident = next(row['id'] for row in api('library')['projects'] if row['name'] == 'Прогулки у воды')
    project = api('project/' + ident)
    header, hero = project['blocks'][:2]
    assert header['tagline'] == 'Однодневные маршруты' and header['layout']['mobile']['tagline_size'] == 15
    assert header['layout']['desktop']['tagline_size'] == 14
    assert hero['layout']['mobile']['button_wide'] and hero['layout']['desktop']['button_gap'] == 20
    assert hero['layout']['desktop']['copy_width'] == 50 and hero['layout']['desktop']['copy_inset'] == 10
    picture = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 90"><circle cx="80" cy="45" r="40" fill="#13664e"/></svg>'
    asset = api('media', picture)
    assert not asset.get('existed')
    filename = asset['name']
    api('media-library/metadata', dict(filename=filename, title='Метка маршрута', source='Студия', rights='Авторская работа'))
    hero['image'] = filename
    api('save', project)
    api('duplicate', {'id': ident})
    page.reload()
    page.locator('#projects').get_by_role('button', name='Прогулки у воды', exact=True).click()
    page.get_by_role('button', name='Медиатека', exact=True).click()
    panel = page.get_by_role('dialog', name='Медиатека')
    panel.get_by_role('combobox', name='Показать', exact=True).select_option('shared')
    card = panel.locator('.media-card').filter(has_text='Метка маршрута')
    card.get_by_role('button', name='Где используется').click()
    expect(card).to_contain_text('Сохранённых проектов — 2')
    expect(card).to_contain_text('Прогулки у воды — копия')
    if captures:
        card.screenshot(path=captures / 'studio-guide-files.png')
    with page.expect_download() as downloaded:
        panel.get_by_role('link', name='Файлы проекта и права · CSV').click()
    rows = list(csv.DictReader(StringIO(downloaded.value.path().read_text('utf-8-sig'))))
    assert len(rows) == 1 and rows[0]['Файл'] == filename
    assert rows[0]['Используется в проектах'] == '2' and rows[0]['Права'] == 'Авторская работа'
    panel.get_by_role('button', name='Закрыть', exact=True).click()
    with page.expect_download() as download:
        page.get_by_role('button', name='Экспорт ZIP').click()
    with ZipFile(download.value.path()) as archive:
        assert sha256(archive.read('assets/' + filename)).hexdigest() == filename.split('.')[0]
        assert 'Однодневные маршруты' in archive.read('index.html').decode()
    print('Installed catalog passed. Separate header fields, edited phone subtitle, banner placement, '
          'shared SVG in two projects, CSV rights and ZIP checked.')


if __name__ == '__main__':
    with sync_playwright() as tools:
        browser = tools.chromium.launch(channel='chrome')
        verify(os.environ['STUDIO_TEST_ORIGIN'], browser)
        browser.close()
