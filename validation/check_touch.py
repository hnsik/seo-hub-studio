"""Touch checks for exported ZIPs. Chromium emulation does not test physical devices."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from presets import block, presets
from storage import Store
from validation.check_exports import SCREENS, offline_page


def check(condition, message):
    if not condition:
        raise ValueError(message)


def settle(page):
    page.evaluate('() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))')


def target(locator):
    box = locator.bounding_box()
    check(box and min(box['width'], box['height']) >= 44, f'Small touch target {locator} {box}')
    check(locator.evaluate("""el => {
        const box = el.getBoundingClientRect()
        return el.contains(document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2))
    }"""), f'Covered touch target {locator} {box}')
    return box


def swipe(page):
    strip = page.locator('.carousel .image-strip')
    strip.evaluate("el => el.scrollIntoView({block: 'center'})")
    settle(page)
    x, y, distance = strip.evaluate("""el => {
        const box = el.getBoundingClientRect()
        return [box.left + box.width * .85, box.top + box.height / 2, box.width * .72]
    }""")
    before = page.evaluate('scrollY')
    session = page.context.new_cdp_session(page)
    try:
        for step in range(11):
            session.send('Input.dispatchTouchEvent', {
                'type': 'touchMove' if step else 'touchStart',
                'touchPoints': [dict(x=x - distance * step / 10, y=y)],
            })
        session.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        strip.evaluate("""el => new Promise((resolve, reject) => {
            const deadline = performance.now() + 4000
            function poll() {
                if (el.scrollLeft > el.clientWidth / 2) resolve()
                else if (performance.now() > deadline) reject(new Error('Carousel did not advance'))
                else requestAnimationFrame(poll)
            }
            poll()
        })""")
    finally:
        session.detach()
    check(page.evaluate('start => scrollX === 0 && Math.abs(scrollY - start) <= 1', before),
          'Horizontal gesture moved the entire page')


def exercise(page, width, height):
    page.set_viewport_size(dict(width=width, height=height))
    page.evaluate('scrollTo(0, 0)')
    settle(page)
    bar = page.locator('.mobile_cta')
    expect(bar).to_be_hidden()
    nav = page.locator('header nav a[href="#about"]')
    target(nav)
    nav.tap()
    page.wait_for_function("location.hash === '#about' && scrollY > 160", timeout=5000)
    expect(bar).to_be_visible()
    settle(page)
    header = page.locator('header')
    head = header.bounding_box()
    check(page.locator('#about').bounding_box()['y'] >= head['y'] + head['height'] - 1, 'Header covers anchor')
    toggle = page.locator('summary').first
    toggle.evaluate("el => el.scrollIntoView({block: 'center'})")
    settle(page)
    target(toggle)
    answer = page.locator('details p').first
    toggle.tap()
    expect(answer).to_be_visible()
    toggle.tap()
    expect(answer).to_be_hidden()
    swipe(page)
    page.evaluate('scrollTo(0, document.body.scrollHeight)')
    settle(page)
    check(page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Horizontal overflow')
    action = target(bar.locator('a'))
    check(action['y'] + action['height'] <= height - 26, 'Action overlaps bottom inset')
    warning = page.locator('.notice p').bounding_box()
    footer = page.locator('footer').bounding_box()
    check(warning['y'] >= head['y'] + head['height'] - 1, 'Header obscures warning at page end')
    check(footer['y'] + footer['height'] <= bar.bounding_box()['y'], 'Action covers footer')
    bar.locator('a').tap()
    page.wait_for_function("Math.abs(document.querySelector('#about').getBoundingClientRect().top - "
                           "document.querySelector('header').getBoundingClientRect().bottom) < 2", timeout=5000)
    page.set_viewport_size(dict(width=height, height=width))
    expect(bar).to_be_hidden()
    expect(page.locator('body')).to_have_css('padding-bottom', '27px')
    check(page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Landscape overflow')


def verify(directory, browser):
    store = Store(directory)
    sites = presets()[:3]
    check({site['name'] for site in sites} == {'Aviamasters', 'Crash Miner', 'Falling Pickaxe'},
          'Verify the list of landing pages')
    images = '\n'.join(f"{item['blocks'][1]['image']}|{item['name']}" for item in sites)
    phones = [(w, h) for w, h in SCREENS if w < 600]
    for project in sites:
        project['blocks'][0]['kind'] = 'sticky_header'
        project['blocks'].insert(2, block('carousel', 'Галерея', images))
        action = block('mobile_cta', button='Вернуться к обзору', url='#about')
        action['layout'] = {'mobile': dict(bar_scroll=160, bar_max_width=430, button_height=52, bar_padding=12)}
        project['blocks'].append(action)
        saved = store.create(project)
        for w, h in phones:
            with offline_page(browser, saved, store.assets, has_touch=True, is_mobile=True) as page:
                page.add_style_tag(content=':root{--site-safe-top:24px;--site-safe-bottom:27px;'
                                           '--site-safe-left:20px;--site-safe-right:12px}')
                try:
                    exercise(page, w, h)
                except Exception as exc:
                    raise RuntimeError(f"{project['name']} {w}x{h}") from exc
    print(f'{len(sites)} sites, {len(sites)*len(phones)} touch sessions and rotations in Chromium {browser.version}.')


if __name__ == '__main__':
    with TemporaryDirectory() as root, sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
        try:
            verify(Path(root), browser)
        finally:
            browser.close()
