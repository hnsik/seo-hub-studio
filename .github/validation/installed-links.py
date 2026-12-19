"""Drive the installed editor on a disposable profile. Only local, synthetic links are used."""
from csv import DictReader
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import uuid4
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright


def verify(origin, browser, profile, fixture, captures=None):
    def api(route, data=None):
        binary = isinstance(data, bytes)
        payload = data if binary or data is None else json.dumps(data).encode()
        request = Request(origin + '/api/' + route, data=payload, headers={'Origin': origin, 'X-Studio': '1',
                          'Content-Type': 'application/octet-stream' if binary else 'application/json'})
        with urlopen(request, timeout=45) as response:
            return json.load(response)

    def create(name, url):
        site = api('import-file', f'<h1>{name}</h1><p>Семейный маршрут на один день</p>'.encode())
        hero = next(row for row in site['blocks'] if row['kind'] == 'hero')
        hero.update(button='Карта прогулки', url=url)
        return api('save', site)

    names = ['Озёрная тропа', 'Парк у реки']
    old = 'https://walk.example/map'
    sites = [create(name, old) for name in names]
    page = browser.new_page(viewport={'width': 1480, 'height': 1220}, accept_downloads=True)
    page.set_default_timeout(20000)
    page.goto(origin)
    panel = page.get_by_role('dialog', name='Менеджер ссылок')

    def open_manager(site):
        page.locator('#projects').get_by_role('button', name=site['name'], exact=True).click()
        page.get_by_role('button', name='Менеджер ссылок', exact=True).click()
        expect(panel.get_by_role('status')).to_contain_text('Найдено ссылок')

    open_manager(sites[0])
    panel.get_by_role('button', name='Библиотека всех проектов').click()
    search = panel.get_by_label('Проект, страница, текст или адрес')
    search.fill('walk.example')
    panel.get_by_role('button', name='Искать по проектам').click()
    expect(panel).to_contain_text('Найдено ссылок · 2. Проектов · 2')
    for site in sites:
        panel.get_by_label(site['name'] + ' · index.html · Карта прогулки').check()
    if captures:
        panel.locator('.link-library .deployments').first.screenshot(path=captures / 'studio-guide-library.png')
    panel.get_by_label('Новый адрес для всех проектов').fill('https://guide.example/route#map')
    tags = panel.get_by_text('Метки UTM для нового адреса', exact=True)
    tags.click()
    panel.get_by_label('utm_source', exact=True).fill('walk')
    tags.click()
    panel.get_by_label('Партнёрская ссылка', exact=True).check()
    disclosure = 'Партнёрская ссылка. При бронировании мы можем получить вознаграждение.'
    panel.get_by_label('Текст раскрытия на затронутых страницах').fill(disclosure)
    panel.get_by_role('button', name='Показать план замены').click()
    address = 'https://guide.example/route?utm_source=walk#map'
    expect(panel).to_contain_text('Новый адрес · ' + address)
    confirm = panel.get_by_role('button', name='Создать копии и заменить ссылки')
    expect(confirm).to_be_disabled()
    for site in sites:
        assert api('project/' + site['id'])['revision'] == site['revision']
    panel.get_by_label('Подтверждаю изменения во всех перечисленных проектах').check()
    if captures:
        panel.locator('.link-replace').screenshot(path=captures / 'studio-guide-plan.png')
    confirm.click()
    expect(panel.get_by_role('status')).to_have_text('Обновлено проектов · 2', timeout=15000)
    for site in sites:
        updated = api('project/' + site['id'])
        assert updated['revision'] == site['revision'] + 1
        assert any(item['url'] == address for item in updated['blocks'])
        assert any(item['kind'] == 'affiliate_disclosure' and item['body'] == disclosure for item in updated['blocks'])
        with page.expect_download() as download:
            panel.get_by_role('link', name='Копия до замены · ' + site['name']).click()
        with ZipFile(download.value.path()) as archive:
            assert archive.testzip() is None
            prior = json.loads(archive.read('project.json'))['project']
            assert prior['blocks'] == site['blocks']
    search.fill('guide.example')
    panel.get_by_role('combobox', name='Тип адреса').select_option('utm')
    expect(panel).to_contain_text('Найдено ссылок · 2. Проектов · 2')
    with page.expect_download() as download:
        panel.get_by_role('button', name='Выгрузить найденные ссылки · CSV').click()
    data = list(DictReader(StringIO(download.value.path().read_text('utf-8-sig'))))
    assert len(data) == 2 and all(row['Адрес'] == address for row in data)
    panel.get_by_role('button', name='Ссылки проекта', exact=True).click()
    panel.get_by_role('button', name='История изменения адресов').click()
    expect(panel).to_contain_text('Было · Карта прогулки — ' + old)
    expect(panel).to_contain_text('Стало · Карта прогулки — ' + address)
    panel.get_by_role('button', name='Закрыть', exact=True).click()
    with page.expect_download() as download:
        page.get_by_role('button', name='Экспорт ZIP', exact=True).click()
    with ZipFile(download.value.path()) as archive:
        html = archive.read('index.html').decode()
        assert address in html and old not in html and disclosure in html
    print('Installed links passed. Two projects, UTM, disclosure, two backup ZIPs, CSV, history and export.')

    # Add 19 valid padded videos and a separate truncated file to the disposable fixture project.
    large = create('Маршруты на видео', old)
    sample = fixture.read_bytes()
    limit = 15 * 1024 * 1024
    media = profile / 'assets'
    assert sha256(sample).hexdigest() == 'a5767d0e7b3769dba533bbc8b0978353d38414e57ae8a4968a75ec5576a9eaad'
    for i in range(20):
        raw = sample[:16] if i == 19 else sample + (limit - len(sample)).to_bytes(4, 'big') + b'free' + bytes([i])
        size = len(raw) if i == 19 else limit
        digest = sha256(raw)
        digest.update(bytes(size - len(raw)))
        filename = digest.hexdigest() + '.mp4'
        with (media / filename).open('xb') as handle:
            handle.write(raw)
            handle.truncate(size)
        large['blocks'].append(dict(id=uuid4().hex, kind='video', title='Запись маршрута', body='',
                                    image=filename, button='', url='', alt=''))
    saved = api('save', large)
    page.reload()
    open_manager(saved)
    panel.get_by_role('button', name='Проверить ссылки проекта').click()
    more = panel.get_by_role('button', name='Продолжить проверку файлов')
    expect(more).to_be_visible(timeout=30000)
    expect(panel).to_contain_text('обработано 18 из 20')
    if captures:
        panel.screenshot(path=captures / 'studio-guide-resume.png')
    page.reload()
    open_manager(saved)
    panel.get_by_role('button', name='История проверок ссылок').click()
    panel.locator('summary').filter(has_text='недоступны 1').click()
    more.click()
    expect(panel).to_contain_text('обработано 20 из 20', timeout=15000)
    expect(more).to_be_hidden()
    latest, prior = api('link-checks/history', {'id': saved['id']})
    assert latest['resources']['remaining'] == 0 and prior['resources']['remaining'] == 2
    assert latest['finding_count'] == 1 and latest['findings'][0]['problem'] == 'format'
    assert latest['revision'] == saved['revision']
    page.close()
    print('Installed media resume passed. 285 MiB, same revision, one malformed MP4 and two deferred files checked.')


if __name__ == '__main__':
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel='chrome')
        verify(os.environ['STUDIO_TEST_ORIGIN'], browser, Path(os.environ['RUNNER_TEMP']) / 'StudioLiveProfile',
               Path('requirements/tests/fixtures/background-sample.mp4'))
        browser.close()
