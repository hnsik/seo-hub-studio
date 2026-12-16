"""Open actual exported ZIP contents in Chromium, without a development server or network."""
from contextlib import contextmanager
from io import BytesIO
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit, unquote
from zipfile import ZipFile

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backup import make_backup, restore_backup
from local_http import content_type
from presets import presets
from render import export
from storage import Store

SCREENS = [(320, 568), (360, 800), (375, 812), (390, 844), (414, 896), (430, 932),
           (768, 1024), (1366, 768), (1440, 900), (1920, 1080)]
LAYOUT = """async () => {
    await document.fonts.ready
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
    const ids = Array.from(document.querySelectorAll('[id]'), item => item.id)
    const missing = Array.from(document.links, a => a.getAttribute('href'))
        .filter(href => href && href.startsWith('#') && href.length > 1 && !ids.includes(href.slice(1)))
    for (const image of document.images) {
        image.loading = 'eager'
        await image.decode()
        if (!image.naturalWidth) throw new Error('Broken image')
    }
    return {
        width: innerWidth, height: innerHeight,
        overflow: document.documentElement.scrollWidth - innerWidth,
        headings: document.querySelectorAll('h1').length, missing,
        duplicates: ids.length - new Set(ids).size
    }
}"""


@contextmanager
def offline_page(browser, project, assets, **options):
    data = export(project, assets)
    name = project['name']
    with ZipFile(BytesIO(data)) as archive:
        if archive.testzip() or len(archive.namelist()) != len(set(archive.namelist())):
            raise ValueError(f'Invalid ZIP for {name}')
        files = {path: archive.read(path) for path in archive.namelist()}
    page = browser.new_page(reduced_motion='reduce', service_workers='block', **options)
    errors = []
    page.on('pageerror', lambda err: errors.append(str(err)))
    page.on('requestfailed', lambda req: errors.append(f'{req.url} {req.failure}'))

    def resource(route):
        address = urlsplit(route.request.url)
        path = unquote(address.path.lstrip('/'))
        if address.scheme == 'https' and address.netloc == 'offline.example' and path in files:
            route.fulfill(body=files[path], content_type=content_type(Path(path)))
        else:
            errors.append(f'Not in export: {route.request.url}')
            route.abort()

    page.route('**/*', resource)
    try:
        page.goto('https://offline.example/index.html')
        yield page
        if errors:
            raise ValueError(f'{name}: {errors}')
    finally:
        page.close()


def inspect(browser, project, assets):
    with offline_page(browser, project, assets) as page:
        for w, h in SCREENS:
            for width, height in [(w, h), (h, w)]:
                page.set_viewport_size(dict(width=width, height=height))
                result = page.evaluate(LAYOUT)
                if (result['overflow'] > 1 or result['headings'] != 1 or result['missing']
                        or result['duplicates'] or (result['width'], result['height']) != (width, height)):
                    raise ValueError(f"{project['name']} {width}x{height}: {result}")


def verify(directory, browser):
    source = Store(directory / 'original')
    target = Store(directory / 'restored')
    templates = presets()
    if len(templates) != 11:
        raise ValueError('Update the list of expected starter templates')
    for project in templates:
        archived = source.create(project)
        copy = restore_backup(make_backup(archived, source.assets), target)
        restored = Store(target.root).get(copy['id'])
        if restored['blocks'] != archived['blocks'] or restored['title'] != archived['title']:
            raise ValueError('Content changed during backup and restore')
        inspect(browser, restored, target.assets)
    print(f'{len(templates)} restored templates, {len(templates)*2*len(SCREENS)} offline ZIP layouts in Chromium {browser.version}.')


if __name__ == '__main__':
    with TemporaryDirectory() as root, sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
        try:
            verify(Path(root), browser)
        finally:
            browser.close()
