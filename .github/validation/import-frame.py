"""Use the installed import UI and exported files to verify all four panel edges."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

SAMPLE = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<title>Северное побережье</title><meta name="description" content="Описание для поиска">
<style>
body{margin:0;background:#f7f4ed;color:#183244;font-family:system-ui,sans-serif}
section{display:grid;grid-template-columns:56% 44%;background:linear-gradient(to bottom,#f5f4ee,#e9ede9 55%,#e0e8ee);
min-height:526px}
.intro{padding:28px;display:grid;align-content:center}
h1{font-size:46px;line-height:110%;color:#104649;font-weight:800;margin:0 0 18px}
p{font-size:19px;line-height:145%;color:#243a4d}
figure{background:linear-gradient(132deg,#13a28d,#254e72);margin:0}
@media(min-width:600px) and (max-width:1023px){
section{grid-template-columns:35% 65%}figure{grid-row:1;grid-column:1}}
@media(max-width:599px){section{grid-template-columns:100%;grid-template-rows:1fr 190px}
h1{font-size:36px}}
</style></head><body><section><div class="intro"><h1>Северное побережье</h1>
<p>Пеший маршрут от маяка до бухты. На прогулку стоит выделить два часа.</p>
</div><figure></figure></section></body></html>"""


def verify(origin, browser):
    page = browser.new_page(viewport={'width': 1440, 'height': 940}, accept_downloads=True)
    page.goto(origin)
    page.get_by_role('button', name='Импорт HTML').click()
    page.get_by_label('Локальный HTML-файл').set_input_files({
        'name': 'coast.html', 'mimeType': 'text/html', 'buffer': SAMPLE.encode()
    })
    page.get_by_label('Измерить оформление в браузере').check()
    page.get_by_role('button', name='Импортировать файл').click()
    page.get_by_role('dialog', name='Результат импорта').get_by_role('button', name='Закрыть', exact=True).click()
    page.locator('#blocks button').nth(1).click()
    page.get_by_role('button', name='Смартфон', exact=True).click()
    page.get_by_role('button', name='Адаптивность', exact=True).click()
    page.get_by_text('Оформление блока', exact=True).click()
    page.get_by_text('Цветная область баннера', exact=True).click()
    edge = page.get_by_label('Положение области')
    expect(edge).to_have_value('bottom')
    edge.select_option('top')
    page.get_by_label('Высота сверху или снизу, px').fill('140')
    expect(page.locator('#status')).to_contain_text('Сохранено')
    page.reload()
    page.locator('#projects').get_by_role('button', name='Северное побережье', exact=True).click()
    with page.expect_download() as download:
        page.get_by_role('button', name='Экспорт ZIP').click()
    with TemporaryDirectory() as root:
        with ZipFile(download.value.path()) as archive:
            assert archive.testzip() is None and 'site.css' in archive.namelist()
            for file in ('index.html', 'site.css'):
                archive.extract(file, root)
        published = browser.new_page()
        published.route('https://export.example/**',
                        lambda route: route.fulfill(path=Path(root) / ('site.css' if route.request.url.endswith('/site.css') else 'index.html'))
                        if route.request.resource_type in ('document', 'stylesheet') else route.abort())
        published.goto('https://export.example/index.html')
        hero = published.locator('.hero')
        expect(hero.locator('h1')).to_have_text('Северное побережье')
        expect(hero.locator('p')).to_have_text('Пеший маршрут от маяка до бухты. На прогулку стоит выделить два часа.')
        expect(hero.locator('h1')).to_have_css('font-weight', '800')
        for width in (320, 390, 599, 600, 768, 1023, 1024, 1366, 1920):
            published.set_viewport_size({'width': width, 'height': 900})
            areas = '"art" "copy"' if width < 600 else '"art copy"' if width < 1024 else '"copy art"'
            expect(hero).to_have_css('grid-template-areas', areas)
            paint = hero.evaluate('el=>getComputedStyle(el,"::before").backgroundImage')
            assert '132deg' in paint and 'rgb(19, 162, 141)' in paint, paint
            if width < 600:
                assert hero.evaluate('el=>getComputedStyle(el).gridTemplateRows').startswith('140px ')
            assert published.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
        print('Installed measured import verified on nine widths. Four panel edges, profile edit, restart of editor page and ZIP OK.')


if __name__ == '__main__':
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel='chrome')
        verify(os.environ['STUDIO_TEST_ORIGIN'], browser)
        browser.close()
