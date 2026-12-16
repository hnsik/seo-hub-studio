"""Offline check of an isolated Studio test profile, its media report and its ZIP."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import struct
from urllib.request import Request, urlopen
from zipfile import ZipFile
import zlib

from playwright.sync_api import expect, sync_playwright


def sample_image():
    def chunk(key, body):
        return struct.pack('>I', len(body)) + key + body + struct.pack('>I', zlib.crc32(key + body))
    pixels = b''.join(b'\x00' + bytes((i * 2, 85, 114)) * 160 for i in range(96))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 160, 96, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(pixels)) + chunk(b'IEND', b''))


def verify(origin, profile, browser, screenshot=None):
    def submit(action, payload):
        raw = isinstance(payload, bytes)
        request = Request(origin + '/api/' + action, data=payload if raw else json.dumps(payload).encode(),
                          headers={'Origin': origin, 'X-Studio': '1',
                                   'Content-Type': 'application/octet-stream' if raw else 'application/json'})
        with urlopen(request, timeout=20) as response:
            return json.load(response)

    image = sample_image()
    name = sha256(image).hexdigest() + '.png'
    target = profile / 'assets' / name
    # Never touch an existing asset. Only the unique, newly created test image is damaged.
    assert not target.exists()
    assert submit('media', image)['name'] == name
    assert target.read_bytes() == image
    project = submit('import-file', '<h1>Путеводитель по маршрутам</h1><p>Описание маршрута</p>'.encode())
    next(row for row in project['blocks'] if row['kind'] == 'hero')['image'] = name
    saved = submit('save', project)
    target.write_bytes(b'truncated-fixture')
    page = browser.new_page(viewport={'width': 1400, 'height': 1080}, accept_downloads=True)
    page.goto(origin)
    page.locator('#projects').get_by_role('button', name=saved['name'], exact=True).click()
    page.get_by_role('button', name='Менеджер ссылок', exact=True).click()
    panel = page.get_by_role('dialog', name='Менеджер ссылок')
    run = panel.get_by_role('button', name='Проверить ссылки проекта')
    run.click()
    expect(panel).to_contain_text('Контрольная сумма SHA-256 не совпадает')
    panel.get_by_text('Восстановить из файла', exact=True).click()
    choose = panel.get_by_label('Исходный файл ' + name)
    approve = panel.get_by_label('Подтверждаю восстановление для всех проектов с этим файлом')
    restore = panel.get_by_role('button', name='Восстановить оригинал')
    choose.set_input_files({'name': 'photo.png', 'mimeType': 'image/png', 'buffer': b'wrong-content'})
    expect(restore).to_be_disabled()
    approve.check()
    restore.click()
    expect(panel).to_contain_text('Выберите исходный файл без изменений')
    assert target.read_bytes() == b'truncated-fixture'
    choose.set_input_files({'name': 'photo.png', 'mimeType': 'image/png', 'buffer': image})
    expect(approve).not_to_be_checked()
    approve.check()
    if screenshot:
        panel.get_by_text('Восстановить из файла', exact=True).locator('../..').screenshot(path=screenshot)
    restore.click()
    expect(panel).to_contain_text('Файл восстановлен.')
    assert target.read_bytes() == image
    assert any(f.read_bytes() == b'truncated-fixture' for f in (profile / 'damaged-assets').glob('*-' + name + '.bak'))
    run.click()
    expect(panel).to_contain_text('недоступны 0')
    reports = submit('link-checks/history', {'id': saved['id']})
    assert len(reports) == 2 and reports[0]['revision'] == reports[1]['revision'] == saved['revision']
    assert reports[0]['finding_count'] == 0 and reports[1]['findings'][0]['problem'] == 'checksum'
    page.reload()
    page.locator('#projects').get_by_role('button', name=saved['name'], exact=True).click()
    with page.expect_download() as download:
        page.get_by_role('button', name='Экспорт ZIP').click()
    with ZipFile(BytesIO(download.value.path().read_bytes())) as site:
        assert site.read('assets/' + name) == image
    print('Resource recovery passed. Wrong file rejected, original restored with prior bytes kept, history and exported ZIP verified.')


if __name__ == '__main__':
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel='chrome')
        verify(os.environ['STUDIO_TEST_ORIGIN'], Path(os.environ['RUNNER_TEMP']) / 'StudioLiveProfile', browser)
        browser.close()
