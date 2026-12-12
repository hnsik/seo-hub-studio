"""Open a real reference comparison and reopen its report in the installed Qt editor."""
import sys
from playwright.sync_api import expect, sync_playwright

source = 'https://fallingpickaxe.cc/'
with sync_playwright() as driver:
    native = driver.chromium.connect_over_cdp(f'http://127.0.0.1:{sys.argv[1]}', timeout=15000, no_defaults=True)
    page = native.contexts[0].pages[0]
    page.locator('#projects').get_by_role('button', name='Falling Pickaxe', exact=True).click()
    expect(page.locator('#name')).to_have_text('Falling Pickaxe')
    page.locator('#competitors').click()
    panel = page.get_by_role('dialog', name='Сравнение страниц и история')
    panel.get_by_label('Публичный URL для сравнения').fill(source)
    with page.expect_response('**/api/competitors/scan', timeout=45000) as scan:
        panel.get_by_role('button', name='Сравнить', exact=True).click()
    response = scan.value
    if not response.ok:
        raise RuntimeError(response.text())
    report = response.json()
    assert report['input'] == 'url' and report['public']['headings_total'] and report['local']['words']
    title = report['public']['title']
    assert title and report['snapshot']
    expect(panel.locator('tbody tr').first.locator('td').last).to_have_text(title)
    panel.get_by_role('button', name='Закрыть', exact=True).click()
    page.reload()
    page.locator('#projects').get_by_role('button', name='Falling Pickaxe', exact=True).click()
    page.locator('#competitors').click()
    panel.get_by_label('Публичный URL для сравнения').fill(source)
    panel.get_by_role('button', name='История URL').click()
    expect(panel.get_by_role('status')).to_have_text('Выберите сохранённый отчёт')
    panel.locator('.geo-table button').first.click()
    expect(panel.locator('tbody tr').first.locator('td').last).to_have_text(title)
    print(f"Installed Qt compared {source} and reopened snapshot {report['snapshot']}.")
    panel.get_by_role('button', name='Сводка референсов').click()
    row = panel.locator('tbody tr').first
    expect(row.locator('td').first).to_have_text(source)
    expect(row.locator('td').nth(4)).to_have_text(title)
    expect(panel.get_by_role('button', name='Скачать сводку CSV')).to_be_visible()
    print('Installed Qt verified the saved URL and title in the project reference summary.')
