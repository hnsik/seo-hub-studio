import sys
from time import monotonic, sleep
from urllib.request import urlopen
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
