import json
import sys
from time import monotonic, sleep
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from playwright.sync_api import expect, sync_playwright

port = sys.argv[1]
endpoint = f'http://127.0.0.1:{port}'
deadline = monotonic() + 30
while True:
    try:
        with urlopen(endpoint + '/json/version', timeout=2) as response:
            if response.status == 200:
                break
    except OSError:
        pass
    if monotonic() >= deadline:
        raise RuntimeError('Native Qt devtools did not open on the local test port')
    sleep(.25)
with sync_playwright() as playwright:
    native = playwright.chromium.connect_over_cdp(endpoint, timeout=15000, no_defaults=True)
    page = native.contexts[0].pages[0]
    for name in ('Crash Miner', 'Aviamasters', 'Falling Pickaxe'):
        page.locator('#projects').get_by_role('button', name=name, exact=True).click(timeout=15000)
        expect(page.locator('#name')).to_have_text(name)
        preview = page.frame_locator('#preview')
        expect(preview.locator('h1')).to_have_text(name, timeout=12000)
        image = preview.locator('.hero img').first
        expect(image).to_be_visible()
        size = image.evaluate('async image => { await image.decode(); return image.naturalWidth; }')
        assert size > 0
        section = preview.locator('details').first
        section.locator('summary').click()
        assert section.evaluate('node => node.open')
        print(f'Installed Qt opened {name}: matching H1, decoded hero image {size}px, interactive FAQ.')
        picker = page.locator('#viewport')
        rotate = page.locator('#rotate-preview')
        body = preview.locator('body')
        for width, height in [(320, 568), (360, 800), (375, 812), (390, 844), (414, 896),
                              (430, 932), (768, 1024), (1024, 768), (1366, 768),
                              (1440, 900), (1920, 1080)]:
            picker.select_option(str(width))
            for rotated in (False, True):
                if rotated:
                    rotate.click()
                expected = [height, width] if rotated else [width, height]
                assert body.evaluate('() => [innerWidth, innerHeight]') == expected, (name, expected)
                overflow = body.evaluate('() => document.documentElement.scrollWidth - innerWidth')
                assert overflow <= 1, (name, expected, overflow)
        print(f'{name}: 22 viewport sizes and orientations passed without horizontal page overflow.')
    picker.select_option('custom')
    page.locator('#custom-viewport').fill('412')
    page.locator('#custom-viewport-height').fill('844')
    rotate.click()
    page.locator('#custom-viewport-height').fill('915')
    expect(page.locator('#viewport-size')).to_have_text('915 × 412 px')
    assert body.evaluate('() => matchMedia("(orientation: landscape)").matches')
    print('Installed Qt verified device and custom viewport dimensions inside the page after rotation.')
    location = urlsplit(page.url)
    origin = f'{location.scheme}://{location.netloc}'
    request = Request(origin + '/api/research/import?name=StudioQA',
        headers={'Origin': origin, 'X-Studio': '1', 'Content-Type': 'text/csv'},
        data=b'country,language,engine,query,source,date,volume\nGB,en,google,studio preview,test,2026-11-30,5')
    with urlopen(request, timeout=10) as response:
        dataset = json.load(response)
    page.locator('#ai-content').click()
    panel = page.get_by_role('dialog')
    panel.get_by_label('Действие', exact=True).select_option('structure')
    expect(panel.get_by_label('Семантическое ядро')).to_have_value(dataset['id'])
    panel.get_by_label('Модель', exact=True).fill('test-model')
    panel.get_by_label('Ключ API', exact=True).fill('sample-key')
    panel.get_by_role('button', name='Сгенерировать черновик').click()
    expect(panel.get_by_role('status').last).to_contain_text('Подтвердите')
    print('Installed Qt loaded the semantic dataset and required consent before any provider call.')
