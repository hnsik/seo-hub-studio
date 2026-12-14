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
        was_open = section.evaluate('node => node.open')
        section.locator('summary').click()
        expect(section).to_have_js_property('open', not was_open)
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
    panel.get_by_role('button', name='Закрыть', exact=True).click()
    page.get_by_role('button', name='Импорт HTML').click()
    markup = b"""<html lang="en"><head><style>
      html{background:#eee}body{color:#111}
      @media(max-width:599px){html{background:#000}body{background:rgba(255,255,255,.5)}}
      @media(min-width:600px) and (max-width:1023px){html{background:#abcdef}}
      </style></head><body><h1>Responsive palette QA</h1><p>Editable palette.</p></body></html>"""
    page.get_by_label('Локальный HTML-файл').set_input_files(
        {'name': 'palette.html', 'mimeType': 'text/html', 'buffer': markup})
    page.get_by_label('Измерить оформление в браузере').check()
    page.get_by_role('button', name='Импортировать файл').click()
    page.get_by_role('dialog', name='Результат импорта').get_by_role('button', name='Закрыть', exact=True).click()
    expect(body.locator('h1')).to_have_text('Responsive palette QA')
    picker.select_option('390')
    expect(page.locator('#viewport-size')).to_have_text('390 × 844 px')
    expect(body).to_have_css('background-color', 'rgb(128, 128, 128)')
    picker.select_option('768')
    expect(page.locator('#viewport-size')).to_have_text('768 × 1024 px')
    expect(body).to_have_css('background-color', 'rgb(171, 205, 239)')
    page.get_by_role('button', name='Дизайн', exact=True).click()
    page.get_by_text('Цвета для смартфона и планшета', exact=True).click()
    page.get_by_label('Профиль цветов сайта').select_option('tablet')
    page.get_by_label('Фон страницы', exact=True).fill('#abc123')
    page.locator('#save').click()
    expect(body).to_have_css('background-color', 'rgb(171, 193, 35)')
    page.reload()
    page.locator('#projects').get_by_role('button', name='Responsive palette QA', exact=True).click()
    expect(body.locator('h1')).to_have_text('Responsive palette QA')
    picker.select_option('768')
    expect(page.locator('#viewport-size')).to_have_text('768 × 1024 px')
    expect(body).to_have_css('background-color', 'rgb(171, 193, 35)')
    picker.select_option('1366')
    expect(body).to_have_css('background-color', 'rgb(238, 238, 238)')
    print('Installed Qt imported a translucent mobile canvas, edited the tablet palette and reopened the saved project.')
    for name in ('Crash Miner', 'Aviamasters', 'Falling Pickaxe'):
        projects = page.locator('#projects')
        projects.get_by_role('button', name=name, exact=True).click()
        expect(page.locator('#name')).to_have_text(name)
        page.get_by_role('button', name='Дублировать', exact=True).click()
        copy_name = name + ' — копия'
        expect(page.locator('#name')).to_have_text(copy_name)
        heading = 'QA ' + name
        page.get_by_label('Заголовок блока').fill(heading)
        page.locator('#save').click()
        expect(body.locator('h1')).to_have_text(heading)
        page.reload()
        projects.get_by_role('button', name=copy_name, exact=True).click()
        expect(body.locator('h1')).to_have_text(heading)
        projects.get_by_role('button', name=name, exact=True).click()
        expect(body.locator('h1')).to_have_text(name)
        print(f'Installed Qt reopened the edited {name} duplicate and verified the original heading.')
    page.locator('#experiments').click()
    experiment = page.get_by_role('dialog', name='A/B-тесты')
    for label, value in [('Посетители A', '1200'), ('Посетители B', '1200'),
                         ('Достигли цели A', '120'), ('Достигли цели B', '240')]:
        experiment.get_by_label(label, exact=True).fill(value)
    experiment.get_by_role('button', name='Рассчитать и сохранить').click()
    expect(experiment.get_by_role('status')).to_contain_text('Выше показатель варианта B.')
    page.reload()
    page.locator('#projects').get_by_role('button', name='Falling Pickaxe', exact=True).click()
    expect(page.locator('#name')).to_have_text('Falling Pickaxe')
    page.locator('#experiments').click()
    experiment.get_by_label('История A/B-тестов').select_option(index=1)
    expect(experiment.get_by_role('status')).to_contain_text('Выше показатель варианта B.')
    expect(experiment.locator('tbody tr')).to_have_count(2)
    experiment.get_by_role('button', name='Закрыть', exact=True).click()
    print('Installed Qt saved the A/B comparison and reopened its results after reloading.')
    from io import BytesIO
    from zipfile import ZipFile
    from datetime import datetime, UTC, timedelta

    with urlopen(origin + '/api/library', timeout=10) as response:
        library = json.load(response)['projects']
    def revision(name):
        item = next(project for project in library if project['name'] == name)
        return {'id': item['id'], 'revision': item['revision']}
    today = datetime.now(UTC).date()
    data = dict(a=revision('Falling Pickaxe'), b=revision('Falling Pickaxe — копия'),
                start=today.isoformat(), end=(today+timedelta(days=6)).isoformat(),
                metric='conversion', dimension='layout', split=50, minimum=100)
    def trial_request(route, payload):
        request = Request(origin + '/api/experiments/' + route, data=json.dumps(payload).encode(),
                          headers={'Origin':origin, 'X-Studio':'1','Content-Type':'application/json'})
        with urlopen(request, timeout=15) as response:
            return response.read()
    session = json.loads(trial_request('start', data))
    try:
        with urlopen(session['url'], timeout=10) as response:
            assert response.headers['Set-Cookie'] and b'/_studio/measure.js' in response.read()
            cookie = response.headers['Set-Cookie'].split(';')[0]
        for value in (b'0', b'1', b'1'):
            request = Request(session['url'] + '_studio/event', data=value,
                              headers={'X-Studio-Trial':session['plan']['trial'], 'Cookie':cookie})
            with urlopen(request, timeout=10) as response:
                assert response.status == 204
        counts = json.loads(trial_request('status', {}))['results']
        assert sum(counts[k]['visitors'] for k in ('a','b')) == sum(counts[k]['events'] for k in ('a','b')) == 1
    finally:
        trial_request('stop', {'trial':session['plan']['trial']})
    with ZipFile(BytesIO(trial_request('package', data))) as archive:
        assert archive.testzip() is None
        for filename in ('wsgi.py','experiment_runtime.py','README.txt','measure.js','a/index.html','b/index.html'):
            assert archive.read(filename), filename
        plan = json.loads(archive.read('plan.json'))['plan']
        assert plan['trial'] != session['plan']['trial']
        assert b'QA Falling Pickaxe' in archive.read('b/index.html')
    counts = dict(trial=plan['trial'], observed=(datetime.now(UTC)-timedelta(seconds=1)).isoformat(),
                  a=dict(visitors=120, events=10), b=dict(visitors=120, events=40))
    report = json.loads(trial_request('results', {'id':data['a']['id'], 'result':counts}))
    assert report['status']=='active' and report['b']['events']==40
    print('Installed Qt verified local visitor deduplication, WSGI archive contents and results import.')
    page.locator('#projects').get_by_role('button', name='Falling Pickaxe — копия', exact=True).click()
    expect(page.locator('#name')).to_have_text('Falling Pickaxe — копия')
    page.locator('#design-assistant').click()
    assistant = page.get_by_role('dialog', name='Помощник по дизайну')
    assistant.get_by_label('Команды дизайна', exact=True).fill('Увеличь главный баннер\nДобавь таблицу характеристик')
    assistant.get_by_role('button', name='Подготовить изменения').click()
    expect(assistant.frame_locator('iframe[title="Предложенный дизайн"]').locator('.data_table h2')).to_have_text('Характеристики')
    assistant.get_by_role('button', name='Применить с сохранением версии').click()
    expect(body.locator('.data_table h2')).to_have_text('Характеристики')
    page.locator('#theme-studio').click()
    themes = page.get_by_role('dialog', name='Генератор тем')
    themes.get_by_label('Палитра до трёх цветов').fill('#072457 #204562 #12767b')
    themes.get_by_role('button', name='Создать тему').click()
    expect(themes).to_contain_text('Контраст текста')
    frame = themes.frame_locator('iframe[title="Предпросмотр темы"]')
    expect(frame.locator('h1')).to_have_text('QA Falling Pickaxe')
    expected = frame.locator('body').evaluate('node => getComputedStyle(node).backgroundColor')
    themes.get_by_label('Название пресета темы').fill('Night QA')
    themes.get_by_role('button', name='Сохранить пресет темы').click()
    expect(themes.get_by_role('status')).to_have_text('Тема сохранена.')
    themes.get_by_label('Подтверждаю применение темы к отмеченным проектам').check()
    themes.get_by_role('button', name='Применить тему').click()
    expect(body).to_have_css('background-color', expected)
    page.reload()
    page.locator('#projects').get_by_role('button', name='Falling Pickaxe — копия', exact=True).click()
    expect(body.locator('.data_table h2')).to_have_text('Характеристики')
    expect(body).to_have_css('background-color', expected)
    page.locator('#theme-studio').click()
    themes.get_by_label('Сохранённая тема').select_option(label='Night QA')
    expect(themes).to_contain_text('Контраст текста')
    themes.get_by_role('button', name='Закрыть', exact=True).click()
    print('Installed Qt applied design commands, saved a theme, reopened its preset and verified both edits.')
    page.locator('#site-wizard').click()
    wizard = page.get_by_role('dialog', name='Мастер создания сайта')
    wizard.get_by_label('Тематика', exact=True).fill('Культура')
    wizard.get_by_label('Название сайта').fill('Музеи города')
    wizard.get_by_label('Тип сайта').select_option('portal')
    wizard.get_by_label('Дополнительные страницы').fill('Каталог|Список музеев\nНовости|Открытие выставки')
    wizard.get_by_role('button', name='Далее').click()
    wizard.get_by_label('Краткое описание').fill('Городской путеводитель')
    wizard.get_by_label('Основной текст').fill('Выставки и события')
    wizard.get_by_role('button', name='Далее').click()
    wizard.get_by_role('button', name='Подготовить черновик').click()
    preview = wizard.frame_locator('iframe[title="Предпросмотр черновика"]')
    expect(preview.locator('h1')).to_have_text('Музеи города')
    wizard.get_by_label('Страница макета').select_option('page-2')
    expect(preview.locator('h1')).to_have_text('Новости')
    wizard.get_by_label('Проверил макет и подтверждаю создание проекта').check()
    wizard.get_by_role('button', name='Создать проект', exact=True).click()
    expect(page.locator('#name')).to_have_text('Музеи города')
    print('Installed Qt wizard created a three-page portal after review.')
    page.locator('#studio-agent').click()
    agent = page.get_by_role('dialog', name='AI-агент')
    agent.get_by_label('Создать копии проектов').check()
    agent.get_by_label('Изменить оформление').check()
    agent.get_by_label('Команды оформления').fill('Акцент #123461')
    agent.get_by_role('button', name='Составить план').click()
    agent.get_by_role('button', name='Выполнить план').click()
    agent.get_by_text('Предпросмотр главной страницы', exact=True).click()
    expect(agent.frame_locator('iframe[title="Предложение для Музеи города"]').locator('h1')).to_have_text('Музеи города')
    agent.get_by_role('button', name='Закрыть', exact=True).click()
    page.locator('#studio-agent').click()
    agent.get_by_label('Журнал агента').select_option(index=1)
    agent.get_by_label('Я проверил изменения и подтверждаю применение').check()
    agent.get_by_role('button', name='Применить изменения').click()
    agent.get_by_role('button', name='Открыть Музеи города — копия').click()
    expect(page.locator('#name')).to_have_text('Музеи города — копия')
    page.reload()
    page.locator('#projects').get_by_role('button', name='Музеи города — копия', exact=True).click()
    expect(body.locator('h1')).to_have_text('Музеи города')
    print('Installed Qt agent reopened its proposal and saved a reviewed copy of the portal.')
    page.locator('#github-sync').click()
    sync = page.get_by_role('dialog', name='GitHub Sync')
    expect(sync.get_by_label('Токен GitHub')).to_have_value('')
    sync.get_by_text('Новый репозиторий', exact=True).click()
    sync.get_by_role('button', name='Создать приватный репозиторий').click()
    expect(sync.get_by_role('status')).to_contain_text('Подтвердите создание приватного репозитория')
    sync.get_by_role('button', name='Закрыть', exact=True).click()
    print('Installed Qt opened GitHub Sync and blocked unconfirmed repository creation.')
    page.locator('#access-control').click()
    access = page.get_by_role('dialog', name='Доступ с телефона и MCP')
    expect(access).to_contain_text('Доступ выключен')
    access.get_by_label('MCP для чтения').check()
    access.get_by_label('Запуск SEO- и мобильной проверок').check()
    access.get_by_label('Предпросмотр страниц на телефоне').check()
    access.get_by_label('Подтверждаю доступ к выбранным данным на один час').check()
    access.get_by_role('button', name='Включить доступ').click()
    try:
        pairing = access.get_by_label('Одноразовый код входа').input_value()
        bearer = access.get_by_label('Токен MCP').input_value()
        access.get_by_role('button', name='Проверить соединение').click()
        expect(access.get_by_role('status')).to_contain_text('Локальный сервер отвечает')
        panel_url = access.locator('p').filter(has_text='Панель · http://127.0.0.1:').inner_text().split(' · ')[1]
        assert urlsplit(panel_url).hostname == '127.0.0.1' and urlsplit(panel_url).scheme == 'http'
        probe = dict(jsonrpc='2.0', id=1, method='tools/call', params=dict(name='list_projects', arguments={}))
        request = Request(panel_url+'mcp', data=json.dumps(probe).encode(), headers={
            'Authorization': 'Bearer '+bearer, 'Content-Type': 'application/json'})
        with urlopen(request, timeout=10) as result:
            shared = json.loads(json.load(result)['result']['content'][0]['text'])
            assert len(shared)==1 and shared[0]['name']=='Музеи города — копия'
        print('Installed MCP scoped a read-only HTTP request to one project.')
        phone_browser = playwright.chromium.launch(channel='chrome')
        try:
            phone = phone_browser.new_page(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
            phone.goto(panel_url)
            phone.get_by_label('Одноразовый код входа').fill(pairing)
            phone.get_by_role('button', name='Войти').click()
            expect(phone.get_by_role('heading',name='Музеи города — копия')).to_be_visible()
            phone.get_by_role('button', name='SEO-аудит').click()
            expect(phone.locator('#data')).to_contain_text('Замечаний —')
            phone.get_by_role('button', name='Показать страницу').click()
            expect(phone.frame_locator('iframe').locator('h1')).to_have_text('Музеи города')
            phone.get_by_role('button', name='Выйти').click()
            expect(phone.locator('#data')).to_be_empty()
            print('Installed phone panel completed login, scoped SEO audit, sandboxed preview and logout.')
        finally:
            phone_browser.close()
    finally:
        access.get_by_role('button', name='Отключить и отозвать доступ').click()
        expect(access.get_by_role('status')).to_contain_text('Ключи отозваны')
        access.get_by_role('button', name='Закрыть', exact=True).click()
        print('Installed Qt revoked both credentials and closed the access port.')
