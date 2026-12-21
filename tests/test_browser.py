from base64 import b64decode
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
import json
from mimetypes import guess_type
from pathlib import Path
from struct import unpack
import os
import re
from tempfile import TemporaryDirectory
from threading import Thread
from zipfile import ZipFile
import unittest
from unittest.mock import Mock, patch

from playwright.sync_api import sync_playwright, expect

from app import make_server

@contextmanager
def browser_server(root):
    with make_server(root) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join(timeout=5)


def open_exported_page(browser, archive_path, width, **options):
    origin = 'https://export.example/'
    with ZipFile(archive_path) as site:
        resources = {origin + filename: (site.read(filename), kind)
                     for filename, kind in [('index.html', 'text/html; charset=utf-8'), ('site.css', 'text/css'),
                                            ('site-order.js', 'text/javascript'), ('site-demo.js', 'text/javascript'),
                                            ('site-motion.js', 'text/javascript')]
                     if filename in site.namelist()}
        resources.update({origin + filename: (site.read(filename), guess_type(filename)[0] or 'application/octet-stream')
                          for filename in site.namelist() if filename.startswith('assets/')})
    page = browser.new_page(viewport={'width': width, 'height': 900}, **options)

    def serve(route):
        resource = resources.get(route.request.url)
        if resource:
            body, content_type = resource
            route.fulfill(body=body, content_type=content_type)
        else:
            route.abort()

    page.route('**/*', serve)
    page.goto(origin + 'index.html')
    return page


class BrowserTests(unittest.TestCase):
    def test_mobile_panel_review_access_and_revocation(self):
        from base64 import b32decode
        from time import time
        from access_gateway import otp
        import studio_agent
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            project = next(i for i in server.store.list() if i['name']=='Aviamasters')
            plan = studio_agent.plan(server.store,dict(projects=[project],allowed=['content'],content={'title':'Заголовок на проверке'}))
            studio_agent.step(server.store,'run',dict(id=plan['id']))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.set_default_timeout(10000)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#access-control').click()
            panel = page.get_by_role('dialog',name='Доступ с телефона и MCP')
            expect(panel).to_contain_text('Доступ выключен')
            for title in ('Решения по правкам агента с телефона','Предпросмотр страниц на телефоне',
                          'Запуск SEO- и мобильной проверок','Статистика и позиции','Расходы и бюджеты'):
                panel.get_by_label(title).check()
            expect(panel.get_by_label('Второй фактор через приложение-аутентификатор')).to_be_checked()
            panel.get_by_label('Подтверждаю доступ к выбранным данным на один час').check()
            panel.get_by_role('button',name='Включить доступ').click()
            key = panel.get_by_label('Одноразовый код входа').input_value()
            seed = b32decode(panel.get_by_label('Секрет TOTP').input_value())
            panel.get_by_role('button',name='Проверить соединение').click()
            expect(panel.get_by_role('status')).to_contain_text('Локальный сервер отвечает')
            phone = browser.new_page(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
            phone.set_default_timeout(10000)
            phone.goto('http://127.0.0.1:'+str(server.gateway.status()['port'])+'/')
            phone.get_by_label('Одноразовый код входа').fill(key)
            phone.get_by_label('Код из аутентификатора').fill(otp(seed,int(time()//30)))
            phone.get_by_role('button',name='Войти').click()
            expect(phone.get_by_role('heading',name='Aviamasters')).to_be_visible()
            expect(phone.locator('#projects option')).to_have_count(1)
            expect(phone.locator('#data')).to_contain_text('Заголовок на проверке')
            phone.get_by_role('button',name='SEO-аудит').click()
            expect(phone.locator('#data')).to_contain_text('Замечаний —')
            phone.get_by_role('button',name='Мобильная проверка').click()
            expect(phone.locator('#data')).to_contain_text('Проверок —')
            phone.get_by_role('button',name='Показать страницу').click()
            frame = phone.frame_locator('iframe[title="Макет сайта"]')
            expect(frame.locator('h1')).to_have_text('Aviamasters')
            self.assertEqual(phone.locator('iframe').get_attribute('sandbox'),'')
            expect(phone.locator('#data')).to_contain_text('Финансы')
            for width in (320,390,768):
                phone.set_viewport_size({'width':width,'height':844})
                self.assertEqual(phone.evaluate('document.documentElement.scrollWidth-innerWidth'),0)
            phone.get_by_label('Я проверил правки').check()
            phone.get_by_role('button',name='Принять').click()
            expect(phone.get_by_role('status')).to_have_text('Изменения сохранены.')
            self.assertEqual(server.store.get(project['id'])['title'],'Заголовок на проверке')
            panel.get_by_role('button',name='Отключить и отозвать доступ').click()
            expect(panel.get_by_role('status')).to_contain_text('Ключи отозваны')
            phone.get_by_role('button',name='Обновить').click()
            expect(phone.get_by_role('status')).to_contain_text('Нет связи')
            expect(phone.locator('#data')).to_be_empty()
            browser.close()

    def test_phone_read_only_hides_actions_and_logs_out(self):
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            grant = server.gateway.start(dict(projects=[x['id'] for x in server.store.list()[:2]],
                                              channels=['mobile'],confirmed=True))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            phone = browser.new_page(viewport={'width':360,'height':780})
            phone.set_default_timeout(10000)
            phone.goto('http://127.0.0.1:'+str(grant['port'])+'/')
            phone.get_by_label('Одноразовый код входа').fill(grant['pair'])
            phone.get_by_role('button',name='Войти').click()
            expect(phone.locator('#projects option')).to_have_count(2)
            expect(phone.locator('#data')).to_contain_text('Публикации')
            expect(phone.get_by_role('button',name='SEO-аудит')).to_have_count(0)
            phone.locator('#projects').select_option(index=1)
            expect(phone.locator('#data')).to_contain_text(server.store.list()[1]['name'])
            phone.get_by_role('button',name='Выйти').click()
            expect(phone.get_by_role('heading',name='Вход в Studio')).to_be_visible()
            expect(phone.locator('#data')).to_be_empty()
            self.assertFalse(server.gateway.status()['paired'])
            browser.close()

    def test_github_sync_push_history_and_restore_copy(self):
        from sync_fixture import PREFIX, PrivateGit, REPOSITORY, TOKEN
        remote = PrivateGit()
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools, \
                patch('github_api.request', side_effect=remote):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.set_default_timeout(10000)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#github-sync').click()
            panel = page.get_by_role('dialog',name='GitHub Sync')
            repo = panel.get_by_label('Приватный репозиторий',exact=True)
            slot = panel.get_by_label('Папка проекта')
            token = panel.get_by_label('Токен GitHub')
            repo.fill(REPOSITORY)
            slot.fill('museum')
            token.fill(TOKEN)
            panel.get_by_role('button',name='Сравнить версии').click()
            expect(panel).to_contain_text('Новая папка проекта')
            expect(panel).to_contain_text(PREFIX+'site/index.html')
            panel.get_by_role('button',name='Отправить коммит').click()
            expect(panel).to_contain_text('отметьте необходимые подтверждения')
            self.assertFalse(remote.updates)
            panel.get_by_label('Проверил текст, код и медиа').check()
            panel.get_by_label('Подтверждаю выбранное действие').check()
            panel.get_by_role('button',name='Отправить коммит').click()
            expect(panel.get_by_role('status')).to_contain_text('Коммит отправлен')
            expect(token).to_have_value('')
            self.assertEqual(len(remote.updates),1)
            page.reload()
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#github-sync').click()
            expect(repo).to_have_value(REPOSITORY)
            expect(slot).to_have_value('museum')
            expect(token).to_have_value('')
            expect(panel).to_contain_text('Журнал синхронизации · 1')
            token.fill(TOKEN)
            panel.get_by_role('button',name='Сравнить версии').click()
            expect(panel).to_contain_text('Версии совпадают')
            panel.get_by_label('История версий GitHub').select_option(index=1)
            expect(panel).to_contain_text('Выбрана версия из истории')
            panel.get_by_label('Подтверждаю выбранное действие').check()
            panel.get_by_role('button',name='Открыть как новый проект').click()
            expect(panel).not_to_be_visible()
            self.assertEqual(len(server.store.list()),4)
            self.assertEqual(len(remote.updates),1)
            browser.close()

    def test_github_sync_requires_creation_consent_and_resets_on_edits(self):
        from sync_fixture import PrivateGit, REPOSITORY, TOKEN
        remote = PrivateGit()
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools, \
                patch('github_api.request', side_effect=remote):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.set_default_timeout(10000)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#github-sync').click()
            panel = page.get_by_role('dialog',name='GitHub Sync')
            panel.get_by_label('Приватный репозиторий',exact=True).fill(REPOSITORY)
            panel.get_by_label('Токен GitHub').fill(TOKEN)
            panel.get_by_text('Новый репозиторий',exact=True).click()
            create = panel.get_by_role('button',name='Создать приватный репозиторий')
            create.click()
            expect(panel).to_contain_text('Подтвердите создание приватного репозитория')
            self.assertFalse(remote.calls)
            panel.get_by_label('Подтверждаю создание приватного репозитория').check()
            create.click()
            expect(panel).to_contain_text('Создан приватный репозиторий')
            self.assertTrue(remote.created[0]['private'])
            panel.get_by_role('button',name='Сравнить версии').click()
            send = panel.get_by_role('button',name='Отправить коммит')
            expect(send).to_be_visible()
            panel.get_by_label('Папка проекта').fill('another')
            expect(send).not_to_be_visible()
            self.assertFalse(remote.updates)
            panel.get_by_role('button',name='Закрыть',exact=True).click()
            page.locator('#github-sync').click()
            expect(panel.get_by_label('Токен GitHub')).to_have_value('')
            browser.close()

    def test_wizard_review_saved_portal(self):
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.set_default_timeout(10000)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#site-wizard').click()
            panel = page.get_by_role('dialog', name='Мастер создания сайта')
            panel.get_by_label('Тематика', exact=True).fill('Культура')
            panel.get_by_label('Название сайта').fill('Городские музеи')
            panel.get_by_label('Тип сайта').select_option('portal')
            panel.get_by_label('Дополнительные страницы').fill('Каталог|Один\nНовости|Два')
            panel.get_by_role('button', name='Далее').click()
            panel.get_by_label('Краткое описание').fill('Гид по городу')
            panel.get_by_label('Основной текст').fill('Выставки и другие события')
            panel.get_by_label('Источники для публикации').fill('https://example.org/')
            panel.get_by_role('button', name='Далее').click()
            panel.get_by_label('Изображение баннера').set_input_files(
                Path(__file__).resolve().parents[1] / 'web/assets/avia.webp')
            panel.get_by_label('Описание изображения').fill('Карта')
            panel.get_by_role('button', name='Подготовить черновик').click()
            preview = panel.frame_locator('iframe[title="Предпросмотр черновика"]')
            expect(preview.locator('h1')).to_have_text('Городские музеи')
            expect(preview.get_by_alt_text('Карта')).to_be_visible()
            panel.get_by_label('Страница макета').select_option('page-2')
            expect(preview.locator('h1')).to_have_text('Новости')
            expect(panel).to_contain_text('Выход за экран')
            page.reload()
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#site-wizard').click()
            panel.get_by_label('История мастера').select_option(index=1)
            panel.get_by_role('button', name='Создать проект', exact=True).click()
            expect(panel).to_contain_text('Подтвердите создание проекта')
            panel.get_by_label('Проверил макет и подтверждаю создание проекта').check()
            panel.get_by_role('button', name='Создать проект', exact=True).click()
            expect(page.locator('#name')).to_have_text('Городские музеи')
            project = server.store.get(server.store.list()[0]['id'])
            self.assertEqual(len(project['pages']), 2)
            self.assertTrue(any(block['kind'] == 'links' for block in project['blocks']))
            browser.close()

    def test_agent_preview_reopen_apply_and_refresh(self):
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.set_default_timeout(10000)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#studio-agent').click()
            panel = page.get_by_role('dialog', name='AI-агент')
            panel.get_by_label('Создать копии проектов').check()
            panel.get_by_label('Изменить оформление').check()
            panel.get_by_label('Команды оформления').fill('Акцент #123461')
            panel.get_by_role('button', name='Составить план').click()
            panel.get_by_role('button', name='Выполнить план').click()
            panel.get_by_text('Предпросмотр главной страницы', exact=True).click()
            preview = panel.frame_locator('iframe[title="Предложение для Aviamasters"]')
            expect(preview.locator('h1')).to_have_text('Aviamasters')
            page.reload()
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#studio-agent').click()
            panel.get_by_label('Журнал агента').select_option(index=1)
            panel.get_by_label('Я проверил изменения и подтверждаю применение').check()
            panel.get_by_role('button', name='Применить изменения').click()
            expect(panel.get_by_role('button', name='Открыть Aviamasters — копия')).to_be_visible()
            panel.get_by_role('button', name='Новый план', exact=True).click()
            expect(panel.get_by_label('Aviamasters — копия · версия 1')).to_be_visible()
            panel.get_by_label('Журнал агента').select_option(index=1)
            panel.get_by_role('button', name='Открыть Aviamasters — копия').click()
            expect(page.locator('#name')).to_have_text('Aviamasters — копия')
            self.assertEqual(server.store.get(server.store.list()[0]['id'])['accent'], '#123461')
            browser.close()

    def test_agent_batch_downloads(self):
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.set_default_timeout(10000)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#studio-agent').click()
            panel = page.get_by_role('dialog', name='AI-агент')
            panel.get_by_role('button', name='Выбрать все').click()
            for check in ('Подготовка ZIP текущих версий', 'Расходы текущего месяца',
                          'Динамика органического трафика', 'Сохранённые снимки конкурентов'):
                panel.get_by_label(check).check()
            panel.get_by_role('button', name='Составить план').click()
            panel.get_by_role('button', name='Выполнить план').click()
            expect(panel).to_contain_text('Загрузите дневные отчёты')
            with page.expect_download() as report:
                panel.get_by_role('button', name='Скачать отчёт JSON').click()
            entry = json.loads(report.value.path().read_bytes())
            self.assertEqual(entry['state'], 'complete')
            self.assertEqual(len(entry['report']['projects']), len(server.store.list()))
            with page.expect_download() as result:
                panel.get_by_role('button', name='Скачать сборку ZIP').click()
            with ZipFile(result.value.path()) as archive:
                self.assertEqual(len([n for n in archive.namelist() if n.endswith('/index.html')]), len(server.store.list()))
            browser.close()

    def test_theme_preview_image_presets_and_apply(self):
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#theme-studio').click()
            panel = page.get_by_role('dialog', name='Генератор тем')
            panel.get_by_label('Изображение или снимок экрана').set_input_files(
                Path(__file__).resolve().parents[1] / 'web/assets/crash.webp')
            panel.get_by_role('button', name='Создать тему').click()
            expect(panel).to_contain_text('Исходные цвета')
            expect(panel).to_contain_text('Контраст текста')
            preview = panel.frame_locator('iframe[title="Предпросмотр темы"]')
            expect(preview.locator('h1')).to_have_text('Aviamasters')
            background = preview.locator('body').evaluate('node => getComputedStyle(node).backgroundColor')
            panel.get_by_label('Название пресета темы').fill('Северное сияние')
            panel.get_by_role('button', name='Сохранить пресет темы').click()
            expect(panel.get_by_role('status')).to_have_text('Тема сохранена.')
            page.reload(wait_until='networkidle')
            page.locator('#theme-studio').click()
            panel.get_by_label('Сохранённая тема').select_option(label='Северное сияние')
            apply = panel.get_by_role('button', name='Применить тему')
            apply.click()
            expect(panel.get_by_role('status')).to_contain_text('подтвердите применение')
            panel.get_by_label('Подтверждаю применение темы к отмеченным проектам').check()
            apply.click()
            expect(panel).to_have_count(0)
            page.reload(wait_until='networkidle')
            expect(page.frame_locator('#preview').locator('body')).to_have_css('background-color', background)
            browser.close()

    def test_design_assistant_previews_rejects_applies_and_reopens(self):
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            store = server.store
            original = store.get(next(item['id'] for item in store.list() if item['name'] == 'Aviamasters'))
            page.locator('#design-assistant').click()
            panel = page.get_by_role('dialog', name='Помощник по дизайну')
            expect(panel.get_by_label('Ключ API')).to_be_hidden()
            panel.get_by_role('button', name='Добавь таблицу характеристик').click()
            prepare = panel.get_by_role('button', name='Подготовить изменения')
            prepare.click()
            preview = panel.frame_locator('iframe[title="Предложенный дизайн"]')
            expect(preview.locator('.data_table h2')).to_be_visible()
            panel.get_by_role('button', name='Отклонить изменения').click()
            self.assertEqual(store.get(original['id']), original)
            panel.get_by_label('Команды дизайна').fill('Акцент #088574\nДобавь страницу Контакты')
            prepare.click()
            panel.get_by_label('Страница предпросмотра').select_option('page-1')
            expect(preview.locator('h1')).to_have_text('Контакты')
            panel.get_by_role('button', name='Применить с сохранением версии').click()
            expect(panel).to_have_count(0)
            expect(page.frame_locator('#preview').locator('h1')).to_have_text('Контакты')
            page.reload(wait_until='networkidle')
            saved = store.get(original['id'])
            self.assertEqual(saved['accent'], '#088574')
            self.assertTrue(saved['pages'][0]['noindex'])
            self.assertEqual(store.snapshot(original['id'], original['revision']), original)
            browser.close()

    def test_local_trial_counts_one_visitor_then_exports_and_imports_results(self):
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#experiments').click()
            panel = page.get_by_role('dialog', name='A/B-тесты')
            panel.get_by_role('combobox', name='Метрика').select_option('click')
            panel.get_by_role('button', name='Запустить локально').click()
            link = panel.get_by_role('link', name='Открыть пробный сайт')
            expect(link).to_be_visible()
            visitor = browser.new_page()
            with visitor.expect_response('**/_studio/event') as visit:
                visitor.goto(link.get_attribute('href'))
            self.assertEqual(visit.value.status, 204)
            heading = visitor.locator('h1').inner_text()
            target = visitor.locator('a[href]').first
            target.evaluate("node => node.addEventListener('click', event => event.preventDefault())")
            with visitor.expect_response('**/_studio/event') as click:
                target.click()
            self.assertEqual(click.value.status, 204)
            with visitor.expect_response('**/_studio/event'):
                visitor.reload()
            self.assertEqual(visitor.locator('h1').inner_text(), heading)
            panel.get_by_role('button', name='Обновить счётчики').click()
            expect(panel).to_contain_text('посетителей 1 · целей 1')
            expect(panel).to_contain_text('посетителей 0 · целей 0')
            panel.get_by_role('button', name='Остановить и очистить пробу').click()
            expect(link).to_have_count(0)
            panel.get_by_role('button', name='14 дней с сегодняшнего дня').click()
            with page.expect_download() as bundle:
                panel.get_by_role('button', name='Скачать A/B-сайт ZIP').click()
            with ZipFile(bundle.value.path()) as archive:
                plan = json.loads(archive.read('plan.json'))['plan']
                self.assertEqual(plan['metric'], 'click')
                for filename in ('a/index.html', 'b/index.html', 'measure.js', 'experiment_runtime.py', 'wsgi.py'):
                    self.assertIn(filename, archive.namelist())
            stats = dict(trial=plan['trial'], observed=datetime.now(UTC).isoformat(),
                         a=dict(visitors=100, events=10), b=dict(visitors=100, events=40))
            panel.locator('input[accept=".json,application/json"]').set_input_files(
                dict(name='results.json', mimeType='application/json', buffer=json.dumps(stats).encode()))
            expect(panel.get_by_role('status')).to_contain_text('Период наблюдения')
            expect(panel).to_contain_text(plan['trial'])
            browser.close()

    def test_native_table_edit_roundtrip(self):
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_label('Тип блока').select_option('custom_html')
            page.locator('#add').click()
            source = page.get_by_label('HTML-фрагмент', exact=True)
            source.fill('<table><tr><th colspan="2">Heading</th></tr>'
                        '<tr><th scope="row">Name</th><td>First</td></tr></table>')
            page.get_by_role('button', name='Редактировать ячейки').click()
            cell = page.get_by_label('Строка 2, ячейка 2')
            expect(cell).to_have_value('First')
            cell.fill('A & B <code>')
            page.get_by_role('button', name='Применить изменения таблицы').click()
            page.locator('#save').click()
            section = page.frame_locator('#preview').locator('.custom_html')
            expect(section.locator('td')).to_have_text('A & B <code>')
            page.reload(wait_until='networkidle')
            expect(section.locator('th[colspan="2"]')).to_have_text('Heading')
            expect(section.locator('th[scope=row]')).to_have_text('Name')
            expect(section.locator('td')).to_have_text('A & B <code>')
            expect(section.locator('iframe,code')).to_have_count(0)
            browser.close()

    def test_experiment_report_reopens_and_withholds_small_sample_winner(self):
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#experiments').click()
            panel = page.get_by_role('dialog', name='A/B-тесты')
            for label, value in [('Посетители A', '50'), ('Посетители B', '50'),
                                 ('Достигли цели A', '0'), ('Достигли цели B', '50')]:
                panel.get_by_label(label, exact=True).fill(value)
            panel.get_by_role('button', name='Рассчитать и сохранить').click()
            expect(panel.get_by_role('status')).to_contain_text('Недостаточная выборка')
            page.reload()
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#experiments').click()
            panel.get_by_label('История A/B-тестов').select_option(index=1)
            expect(panel.get_by_role('status')).to_contain_text('Недостаточная выборка')
            expect(panel.locator('tbody tr')).to_have_count(2)
            with page.expect_download() as result:
                panel.get_by_role('button', name='Скачать отчёт A/B в CSV').click()
            self.assertIn(',small', result.value.path().read_text())
            stamp = panel.get_by_label('Начало по UTC').input_value()
            csv_data = f'date,visitor,variant,conversion\n{stamp},one,A,1\n{stamp},two,B,0'
            panel.locator('input[accept=".csv,text/csv"]').set_input_files(
                dict(name='visits.csv', mimeType='text/csv', buffer=csv_data.encode()))
            expect(panel.get_by_role('status')).to_contain_text('Счётчики заполнены')
            expect(panel.get_by_label('Достигли цели A')).to_have_value('1')
            expect(panel.get_by_label('Достигли цели B')).to_have_value('0')
            browser.close()

    def test_keyword_structure_draft_reopens_without_modifying_page(self):
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            origin = f'http://127.0.0.1:{server.server_port}'
            headers = {'Origin': origin, 'X-Studio': '1'}
            response = page.request.post(origin + '/api/research/import?name=Keywords', headers=headers,
                data=b'country,language,engine,query,source,date,volume\nGB,en,google,garden guide,report,2026-11-25,10')
            self.assertTrue(response.ok, response.text())
            page.goto(origin)
            page.locator('#ai-content').click()
            panel = page.get_by_role('dialog')
            panel.get_by_label('Действие', exact=True).select_option('structure')
            panel.get_by_label('Модель', exact=True).fill('test-model')
            panel.get_by_label('Ключ API', exact=True).fill('sample-key')
            submit = panel.get_by_role('button', name='Сгенерировать черновик')
            with patch('ai_content.generate', return_value='Garden guide — /guide') as generate:
                submit.click()
                expect(panel.get_by_role('status').last).to_contain_text('Подтвердите')
                generate.assert_not_called()
                panel.get_by_label('Разрешаю отправку выбранного семантического ядра', exact=False).check()
                panel.get_by_label('Ключ API', exact=True).fill('sample-key')
                submit.click()
                expect(panel.get_by_label('Черновик', exact=True)).to_have_value('Garden guide — /guide')
                self.assertIn('garden guide', generate.call_args.args[-1])
            expect(panel.get_by_role('button', name='Применить выбранный черновик')).to_be_disabled()
            page.reload()
            page.locator('#ai-content').click()
            panel.get_by_label('История черновиков').select_option(index=1)
            self.assertIn('garden guide', panel.get_by_label('Исходный текст').input_value())
            expect(panel.get_by_label('Черновик', exact=True)).to_have_value('Garden guide — /guide')
            expect(panel.get_by_role('button', name='Применить выбранный черновик')).to_be_disabled()
            browser.close()

    def test_device_preview_dimensions_and_orientation(self):
        profiles = [(320, 568), (360, 800), (375, 812), (390, 844), (414, 896),
                    (430, 932), (599, 900), (768, 1024), (1024, 768), (1366, 768),
                    (1440, 900), (1600, 900), (1920, 1080)]
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{server.server_port}')
            picker = page.locator('#viewport')
            rotate = page.locator('#rotate-preview')
            frame = page.locator('#preview').element_handle().content_frame()

            def check(width, height):
                expect(page.locator('#viewport-size')).to_have_text(f'{width} × {height} px')
                frame.wait_for_function('''([w, h]) => innerWidth === w && innerHeight === h &&
                    matchMedia("(orientation: landscape)").matches === (w > h)''', arg=[width, height], timeout=5000)

            for width, height in profiles:
                picker.select_option(str(width))
                check(width, height)
                rotate.click()
                check(height, width)
            picker.select_option('custom')
            check(1920, 600)
            expect(rotate).to_be_disabled()
            page.locator('#custom-viewport').fill('412')
            page.locator('#custom-viewport-height').fill('844')
            rotate.click()
            page.locator('#custom-viewport-height').fill('915')
            check(915, 412)
            page.locator('#custom-viewport-height').fill('99')
            check(915, 412)
            rotate.click()
            check(412, 915)
            page.locator('#custom-viewport-height').fill('')
            check(412, 600)
            page.locator('[data-size="390"]').click()
            check(390, 844)
            browser.close()

    def test_compliance_review_reopens_and_requires_sourced_resolution(self):
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.locator('#compliance').click()
            panel = page.get_by_role('dialog')
            panel.get_by_label('Целевая страна').select_option('GB')
            panel.get_by_label('Область проверки').select_option('advertising')
            panel.get_by_label('Вывод проверки').select_option('restricted')
            panel.get_by_label('Адрес источника').fill('https://authority.example/rules')
            panel.get_by_label('Основание вывода').fill('Scope reviewed')
            panel.get_by_label('Существенное ограничение').check()
            panel.get_by_role('button', name='Сохранить вывод').click()
            expect(panel.get_by_role('status')).to_have_text('Вывод сохранён.')
            expect(panel.get_by_text('массовая отправка заблокированы', exact=False)).to_be_visible()
            page.reload()
            page.locator('#compliance').click()
            panel.get_by_label('Область проверки').select_option('advertising')
            expect(panel.get_by_label('Основание вывода')).to_have_value('Scope reviewed')
            panel.get_by_label('Вывод проверки').select_option('allowed')
            panel.get_by_label('Повторная проверка').check()
            panel.get_by_label('Основание вывода').fill('Restriction resolved')
            panel.get_by_role('button', name='Сохранить вывод').click()
            expect(panel.get_by_text('Существенных ограничений в журнале проекта нет.')).to_be_visible()
            panel.get_by_role('button', name='История проверок').click()
            expect(panel.locator('ol li')).to_have_count(2)
            browser.close()

    def test_offline_content_plan_and_competing_pages_reopen(self):
        from test_seo_reviews import BASE, HEADER, QUERY, observation
        with (TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.locator('#competitors').click()
            panel = page.get_by_role('dialog')
            panel.get_by_label('Публичный URL для сравнения').fill(BASE)
            panel.get_by_label('Сохранённый HTML в UTF-8').set_input_files(dict(
                name='source.html', mimeType='text/html', buffer=b'<h2>Lunar dust?</h2><p>Known hazards.</p>'))
            panel.get_by_role('button', name='Сравнить файл').click()
            expect(panel.get_by_text('Добавить раздел · Lunar dust?')).to_be_visible()
            panel.get_by_role('button', name='История URL').click()
            expect(panel.get_by_role('status')).to_have_text('Выберите сохранённый отчёт')
            panel.locator('.geo-table button').first.click()
            with page.expect_download() as download:
                panel.get_by_role('button', name='Скачать контент-план CSV').click()
            self.assertIn('Lunar dust?', download.value.path().read_text('utf-8-sig'))
            panel.get_by_role('button', name='Сводка референсов').click()
            expect(panel.locator('tbody tr')).to_have_count(1)
            with page.expect_download() as summary:
                panel.get_by_role('button', name='Скачать сводку CSV').click()
            import csv
            with summary.value.path().open(encoding='utf-8-sig', newline='') as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(rows[0]['Исходный URL'], BASE)
            self.assertEqual(rows[0]['H2'], '1')
            panel.get_by_role('button', name='Закрыть', exact=True).click()
            page.locator('#cannibalization').click()
            report = '\n'.join((HEADER, observation(QUERY, ''), observation(QUERY + ' guide', 'manual.html'))).encode()
            panel.get_by_label('Отчёт Google').set_input_files(dict(name='data.csv', mimeType='text/csv', buffer=report))
            panel.get_by_role('button', name='Импортировать CSV').click()
            expect(panel.get_by_role('status')).to_contain_text('пар страниц: 1')
            page.reload()
            page.locator('#cannibalization').click()
            panel.get_by_text('близкие запросы', exact=False).click()
            expect(panel.get_by_text('средняя позиция: 4', exact=False)).to_have_count(2)
            browser.close()

    def test_ai_budget_quote_and_limit_are_applied_in_the_editor(self):
        import json

        response = Mock(status=200)
        response.read.return_value = json.dumps({'output': [{'type': 'message',
            'content': [{'type': 'output_text', 'text': 'Budgeted title'}]}]}).encode()
        connection = Mock()
        connection.getresponse.return_value = response
        with (TemporaryDirectory() as directory, patch('ai_content.HTTPSConnection', return_value=connection) as transport,
              browser_server(directory) as server, sync_playwright() as tools):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            opener = page.get_by_role('button', name='Лимиты API', exact=True)
            opener.click()
            budgets = page.get_by_role('dialog', name='Лимиты API')
            budgets.get_by_label('Модель оценки').fill('studio-fixture')
            budgets.get_by_label('Оценка стоимости').fill('0.04')
            budgets.get_by_role('button', name='Сохранить оценку').click()
            expect(budgets.get_by_role('status')).to_have_text('Оценка сохранена.')
            budgets.get_by_label('Сумма лимита').fill('0.04')
            budgets.get_by_role('button', name='Сохранить лимит API').click()
            expect(budgets.get_by_role('status')).to_have_text('Лимит сохранён.')
            budgets.get_by_role('button', name='Закрыть', exact=True).click()
            page.locator('#ai-content').click()
            editor = page.get_by_role('dialog', name='AI-редактор')
            editor.get_by_label('Модель', exact=True).fill('studio-fixture')
            editor.get_by_label('Поле', exact=True).select_option('title')
            check = editor.get_by_role('button', name='Проверить стоимость запроса')
            check.click()
            expect(editor.get_by_text('Резерв 0,04 USD')).to_be_visible()
            transport.assert_not_called()
            editor.get_by_label('Ключ API', exact=True).fill('fixture_api_key')
            editor.get_by_role('checkbox').check()
            editor.get_by_role('button', name='Сгенерировать черновик').click()
            expect(editor.get_by_label('Черновик', exact=True)).to_have_value('Budgeted title')
            transport.assert_called_once()
            check.click()
            expect(editor.get_by_text('Недостаточно средств в лимите проекта', exact=False)).to_be_visible()
            transport.assert_called_once()
            editor.get_by_role('button', name='Закрыть', exact=True).click()
            opener.click()
            expect(budgets.get_by_text('Ответ получен, расход по оценке', exact=False)).to_be_visible()
            browser.close()

    def test_signed_update_requires_version_confirmation_and_reopens_prepared_package(self):
        from test_desktop_updates import GITHUB_TOKEN, INSTALLER_BYTES, ReleaseFixture

        with (TemporaryDirectory() as directory, ReleaseFixture().upstream() as release,
              browser_server(directory) as server, sync_playwright() as tools):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            opener = page.get_by_role('button', name='Обновления Studio', exact=True)
            opener.click()
            dialog = page.get_by_role('dialog', name='Обновления Studio')
            token = dialog.get_by_label('Токен GitHub с правом чтения выпусков')
            token.fill(GITHUB_TOKEN)
            dialog.get_by_role('button', name='Проверить выпуск').click()
            expect(dialog.get_by_role('status')).to_have_text('Подпись опубликованного выпуска подтверждена.')
            expect(dialog.get_by_role('listitem')).to_have_text('Проверенная тестовая версия')
            prepare = dialog.get_by_role('button', name='Подготовить установщик и копию профиля')
            expect(prepare).to_be_disabled()
            dialog.get_by_label('Подтвердите номер выпуска').fill(release.release)
            prepare.click()
            expect(dialog.get_by_role('status')).to_have_text('Установщик проверен. Копия профиля сохранена.')
            expect(token).to_have_value('')
            package = server.updates.status()['package']
            self.assertEqual(Path(package['installer']).read_bytes(), INSTALLER_BYTES)
            self.assertTrue((Path(package['profile']) / 'studio.sqlite3').is_file())
            page.reload()
            opener.click()
            expect(dialog.get_by_text(package['installer'], exact=False)).to_be_visible()
            expect(token).to_have_value('')
            expect(prepare).to_be_disabled()
            browser.close()

    def test_finance_budget_is_saved_and_reopens_in_the_selected_month(self):
        import finance

        with (TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            project = next(row for row in server.store.list() if row['name'] == 'Aviamasters')
            opener = page.get_by_role('button', name='Финансы проекта', exact=True)
            opener.click()
            box = page.get_by_role('dialog', name='Финансы проекта')
            month = box.get_by_label('Месяц отчёта')
            amount = box.get_by_label('Лимит расходов')
            expect(box.get_by_role('button', name='Сохранить месячный бюджет')).to_be_enabled()
            chosen = month.input_value()
            amount.fill('10.00')
            box.get_by_role('button', name='Сохранить месячный бюджет').click()
            expect(box.get_by_role('status')).to_have_text('Месячный бюджет сохранён.')
            expect(box.get_by_role('listitem').filter(has_text='лимит 10,00')).to_contain_text('остаток 10,00')
            with server.store.connect() as db:
                finance.record(db, project['id'], dict(day=chosen + '-01', currency='USD', kind='cost',
                                                       category='ai', amount='12.50'))
            page.reload()
            opener.click()
            expect(amount).to_have_value('10.00')
            expect(box.get_by_role('listitem').filter(has_text='лимит 10,00')).to_contain_text('перерасход 2,50')
            browser.close()

    def test_telegram_settings_and_explicit_test_reopen_without_exposing_token(self):
        from test_telegram_notifications import CHAT, TOKEN

        with (TemporaryDirectory() as directory, patch('telegram_api.send_message', return_value=('sent', 0)) as send,
              browser_server(directory) as server, sync_playwright() as tools):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            opener = page.get_by_role('button', name='Уведомления Telegram', exact=True)
            opener.click()
            box = page.get_by_role('dialog', name='Уведомления Telegram')
            test = box.get_by_role('button', name='Отправить тестовое сообщение')
            expect(test).to_be_disabled()
            box.get_by_label('ID чата Telegram').fill(CHAT)
            secret = box.get_by_label('Токен бота Telegram')
            secret.fill(TOKEN)
            box.get_by_label('Начало тихих часов').fill('22:30')
            box.get_by_label('Конец тихих часов').fill('07:30')
            box.get_by_label('Ошибка DNS', exact=True).check()
            box.get_by_role('button', name='Сохранить уведомления').click()
            expect(box.get_by_role('status')).to_have_text('Настройки уведомлений сохранены.')
            send.assert_not_called()
            expect(secret).to_have_value('')
            test.click()
            expect(box.get_by_role('status')).to_have_text('Тестовое сообщение доставлено.')
            send.assert_called_once()
            page.reload()
            opener.click()
            expect(secret).to_have_value('')
            expect(box.get_by_label('ID чата Telegram')).to_have_value(CHAT)
            expect(box.get_by_label('Ошибка DNS', exact=True)).to_be_checked()
            expect(box.get_by_label('Начало тихих часов')).to_have_value('22:30')
            expect(box.get_by_role('listitem').filter(has_text='Доставлено')).to_be_visible()
            browser.close()

    def test_preview_profiles_and_custom_dimensions_rotate_at_the_exact_size(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            expect(page.frame_locator('#preview').locator('h1')).to_have_text('Aviamasters')
            frame = page.locator('#preview').element_handle().content_frame()
            profile = page.get_by_label('Ширина предпросмотра')
            rotate = page.get_by_role('button', name='Повернуть экран', exact=True)
            def expect_size(width, height):
                frame.wait_for_function('([width, height]) => innerWidth === width && innerHeight === height',
                                        arg=[width, height], timeout=5000)

            profiles = [(320, 568), (360, 800), (375, 812), (390, 844), (414, 896), (430, 932),
                        (768, 1024), (1024, 768), (1366, 768), (1440, 900), (1920, 1080)]
            for width, height in profiles:
                profile.select_option(str(width))
                expect_size(width, height)
                expect(rotate).to_be_enabled()
            profile.select_option('1024')
            rotate.click()
            expect_size(768, 1024)
            profile.select_option('custom')
            page.get_by_label('Пользовательская ширина, px').fill('333')
            height = page.get_by_label('Пользовательская высота, px')
            expect(rotate).to_be_disabled()
            height.fill('711')
            expect_size(333, 711)
            rotate.click()
            expect_size(711, 333)
            height.fill('')
            frame.wait_for_function('() => innerWidth === 333', timeout=5000)
            expect(rotate).to_be_disabled()
            browser.close()

    def test_mobile_audit_measures_rendered_devices_and_desktop_content(self):
        from presets import block, project
        from test_image_processing import raster_fixture

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            png = raster_fixture()
            name = sha256(png).hexdigest() + '.png'
            (server.store.assets / name).write_bytes(png)
            hero = dict(block('hero', 'Audited landing'), image=name, alt='Small source image')
            nav = block('navigation', 'Menu', 'About|https://example.org/about')
            small = dict(block('text', 'Reading sample', 'Tiny type to check in the mobile report.'),
                         layout={'mobile': {'text_size': 14}})
            hidden = dict(block('text', 'Desktop instructions', 'Read this information before proceeding.'),
                          layout={'mobile': {'hidden': True}})
            overlap = dict(block('text', 'Moved section', 'Block with a vertical offset.'),
                           layout={'mobile': {'position': 'relative', 'relative_offset': -65}})
            small_link = block('links', 'Resources', 'Source|https://example.org/resource')
            site = project('Rendered audit', '', '#112233', '#654880', [hero, nav, small, hidden, overlap, small_link])
            site['page_code'] = dict(html='<p>Layout sample</p>',
                css='@media (max-width:599px){.page-code-fragment{width:calc(100% + 30px)}}', js='')
            saved = server.store.create(site)
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Rendered audit', exact=True).click()
            expect(page.locator('#name')).to_have_text('Rendered audit')
            page.get_by_role('button', name='Мобильные проверки', exact=True).click()
            result = page.get_by_role('dialog', name='Мобильные проверки')
            expect(result.get_by_role('status')).to_have_text('Браузерные измерения завершены.', timeout=15000)
            expect(result.locator('.mobile-audit-width')).to_have_count(3)
            for width in (320, 390, 430):
                summary = result.get_by_text(re.compile(rf'^{width} px · '))
                expect(summary).to_be_visible()
            result.get_by_text(re.compile(r'^320 px · ')).click()
            report = result.locator('.mobile-audit-width').first

            def metric(label):
                return report.get_by_text(label, exact=True).locator('xpath=following-sibling::dd[1]')

            expect(metric('Viewport для ширины устройства')).to_have_text('Да')
            expect(metric('Видимые заголовки H1')).to_have_text('1')
            expect(metric('Горизонтальная прокрутка')).to_have_text(re.compile(r'^[1-9]\d* px$'))
            expect(metric('Перекрытия блоков')).to_have_text(re.compile(r'^[1-9]\d*$'))
            expect(metric('Отличия от основного контента десктопа')).to_have_text('1')
            expect(metric('Готовность DOM')).to_have_text(re.compile(r'^\d+ мс$'))
            expect(metric('Загрузка локального предпросмотра')).to_have_text(re.compile(r'^\d+ мс$'))
            expect(report.get_by_text('Tiny type to check in the mobile report.', exact=True)).to_be_visible()
            expect(report.get_by_text('Desktop instructions', exact=True)).to_be_visible()
            taps = report.get_by_text('Мелкие ссылки и элементы управления', exact=True).locator('xpath=following-sibling::ul[1]')
            expect(taps.get_by_text('Source', exact=True)).to_be_visible()
            expect(taps.get_by_text('About', exact=True)).to_have_count(0)
            expect(report.get_by_text(re.compile(r'^Small source image · 96 → \d+ px$'))).to_be_visible()
            self.assertEqual(server.store.get(saved['id'])['revision'], saved['revision'])
            result.get_by_role('button', name='Посмотреть предложения по адаптации').click()
            expect(page.get_by_role('dialog', name='Мобильная адаптация страницы')).to_be_visible()
            browser.close()

    def test_imported_page_shows_mobile_changes_before_selective_apply(self):
        html = b"""<!doctype html><html lang="en"><head><title>Adaptive import test</title></head><body>
        <h1>Adaptive import test</h1>
        <nav><a href="#offers">Offers</a><a href="https://example.org/docs">Documentation</a></nav>
        <h2 id="offers">Offers</h2>
        <table><tr><th>Plan</th><th>Price</th></tr><tr><td>Standard</td><td>20</td></tr></table>
        </body></html>"""
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_role('button', name='Импорт HTML', exact=True).click()
            importer = page.get_by_role('dialog', name='Импорт HTML')
            importer.get_by_label('Локальный HTML-файл').set_input_files(
                {'name': 'adaptive.html', 'mimeType': 'text/html', 'buffer': html})
            importer.get_by_role('button', name='Импортировать файл').click()
            imported = page.get_by_role('dialog', name='Результат импорта')
            imported.get_by_role('button', name='Предложения по мобильной адаптации').click()
            lab = page.get_by_role('dialog', name='Мобильная адаптация страницы')
            lab.get_by_label('Ширина мобильного сравнения', exact=True).select_option('320')
            expect(lab.get_by_label('Вертикальное меню', exact=True)).to_be_checked()
            expect(lab.get_by_label('Таблицы для узкого экрана', exact=True)).to_be_checked()
            before = lab.frame_locator('iframe[title="До адаптации"]')
            after = lab.frame_locator('iframe[title="С выбранной адаптацией"]')
            expect(before.locator('.navigation ul')).to_have_css('flex-direction', 'row')
            expect(after.locator('.navigation ul')).to_have_css('flex-direction', 'column')
            expect(after.locator('.navigation a').first).to_have_css('min-height', '44px')
            expect(after.locator('.table-scroll table')).to_have_css('table-layout', 'fixed')
            width_delta = 'el => el.scrollWidth - el.clientWidth'
            self.assertGreater(before.locator('.table-scroll').evaluate(width_delta), 0)
            self.assertEqual(after.locator('.table-scroll').evaluate(width_delta), 0)
            expect(lab.get_by_text('Горизонтальный выход 0 px · Перекрытия блоков 0', exact=True)).to_have_count(2)
            current = next(row for row in server.store.list() if row['name'] == 'Adaptive import test')
            self.assertEqual(current['revision'], 1)
            lab.get_by_label('Вертикальное меню', exact=True).uncheck()
            expect(after.locator('.navigation ul')).to_have_css('flex-direction', 'row')
            lab.get_by_role('button', name='Применить выбранную адаптацию').click()
            expect(lab).to_be_hidden()
            with page.expect_download() as downloaded:
                page.get_by_role('button', name='Экспорт ZIP', exact=True).click()
            exported = open_exported_page(browser, downloaded.value.path(), 320)
            expect(exported.locator('.table-scroll table')).to_have_css('table-layout', 'fixed')
            expect(exported.locator('.navigation ul')).to_have_css('flex-direction', 'row')
            page.reload()
            page.get_by_role('button', name='Adaptive import test', exact=True).click()
            page.get_by_role('button', name='Мобильная адаптация', exact=True).click()
            expect(lab.get_by_label('Вертикальное меню', exact=True)).to_be_checked()
            expect(lab.get_by_label('Таблицы для узкого экрана', exact=True)).to_have_count(0)
            browser.close()

    def test_mobile_comparison_measures_and_previews_an_overlapping_block_fix(self):
        from presets import block, project

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            first = block('text', 'First section', 'A paragraph. ' * 40)
            second = dict(block('text', 'Second section', 'Another paragraph. ' * 12),
                          layout=dict(mobile=dict(position='relative', relative_offset=-120)))
            site = project('Measured mobile', '', '#112233', '#654880', [first, second])
            original = server.store.create(site)
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Measured mobile', exact=True).click()
            expect(page.locator('#name')).to_have_text('Measured mobile')
            page.get_by_role('button', name='Мобильная адаптация', exact=True).click()
            lab = page.get_by_role('dialog', name='Мобильная адаптация страницы')
            expect(lab.locator('.mobile-plan-screen').first).to_contain_text('Перекрытия блоков 1')
            expect(lab.locator('.mobile-plan-screen').last).to_contain_text('Перекрытия блоков 0')
            expect(lab.get_by_text('Second section · Снять вертикальное смещение блока')).to_be_visible()
            self.assertEqual(server.store.get(original['id'])['revision'], original['revision'])
            browser.close()

    def test_page_code_preview_source_export_and_undo(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_role('button', name='Код страницы', exact=True).click()
            lab = page.get_by_role('dialog', name='Редактор кода страницы')
            lab.get_by_text('Сгенерированный HTML', exact=True).click()
            expect(lab.get_by_label('Сгенерированный HTML', exact=True)).to_have_value(
                re.compile(r'<h1[^>]*>Aviamasters</h1>'))
            lab.get_by_label('HTML страницы').fill('<p id="custom-note">Static page note</p>')
            lab.get_by_role('button', name='CSS', exact=True).click()
            css = lab.get_by_label('CSS страницы')
            css.fill('body{background-image:url(https://example.org/cover.png)}')
            lab.get_by_role('button', name='Проверить код').click()
            expect(lab.get_by_text('CSS · Сетевые ресурсы в коде страницы отключены.')).to_be_visible()
            css.fill('.hero h1,#custom-note{color:rgb(51, 102, 153)}')
            lab.get_by_role('button', name='JavaScript', exact=True).click()
            lab.get_by_label('JavaScript страницы').fill(
                "document.querySelector('.hero h1').textContent = 'Sandbox heading'")
            lab.get_by_role('button', name='Запустить предпросмотр').click()
            sandbox = lab.frame_locator('iframe')
            expect(sandbox.locator('.hero h1')).to_have_text('Sandbox heading')
            expect(sandbox.locator('.hero h1')).to_have_css('color', 'rgb(51, 102, 153)')
            sandbox_image = sandbox.locator('.hero img')
            self.assertTrue(sandbox_image.get_attribute('src').startswith('data:image/webp;base64,'))
            self.assertEqual(sandbox.locator('body').evaluate('() => window.origin'), 'null')
            lab.get_by_role('button', name='Сохранить код').click()
            expect(lab.get_by_role('status')).to_have_text('Код сохранён в истории проекта.')
            lab.get_by_role('button', name='Закрыть', exact=True).click()
            preview = page.frame_locator('#preview')
            expect(preview.locator('.hero h1')).to_have_text('Aviamasters')
            expect(preview.locator('#custom-note')).to_have_css('color', 'rgb(51, 102, 153)')
            page.get_by_role('button', name='Отменить правку').click()
            expect(preview.locator('#custom-note')).to_have_count(0)
            page.get_by_role('button', name='Повторить правку').click()
            expect(preview.locator('#custom-note')).to_have_text('Static page note')
            with page.expect_download() as output:
                page.get_by_role('button', name='Экспорт ZIP', exact=True).click()
            with ZipFile(output.value.path()) as archive:
                html = archive.read('index.html')
                self.assertIn(b'Static page note', html)
                self.assertIn(b'.hero h1,#custom-note{color:rgb(51, 102, 153)}', html)
                self.assertNotIn(b'Sandbox heading', html)
            page.reload()
            expect(preview.locator('#custom-note')).to_have_text('Static page note')
            browser.close()

    def test_responsive_block_dimension_ranges_apply_in_export(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_label('Тип блока').select_option('text')
            page.locator('#add').click()
            expect(page.locator('#blocks button[aria-current="true"]')).to_contain_text('Текст')
            page.get_by_label('Заголовок блока', exact=True).fill('Constraint example')
            page.get_by_role('button', name='Адаптивность', exact=True).click()
            page.get_by_role('combobox', name='Устройство', exact=True).select_option('mobile')
            for label, value in (('Ширина блока, %', '50'), ('Минимальная ширина блока, px', '240'),
                                 ('Максимальная ширина блока, px', '280'), ('Высота блока, px', '150'),
                                 ('Минимальная высота блока, px', '120'), ('Максимальная высота блока, px', '145')):
                page.get_by_label(label, exact=True).fill(value)
            frame = page.frame_locator('#preview')
            target = frame.locator('section').filter(has=frame.get_by_role('heading', name='Constraint example'))
            expect(target).to_have_css('width', '240px')
            expect(target).to_have_css('height', '145px')
            expect(target).to_have_css('overflow-y', 'auto')
            with page.expect_download() as output:
                page.get_by_role('button', name='Экспорт ZIP', exact=True).click()
            exported = open_exported_page(browser, output.value.path(), 390)
            target = exported.locator('section').filter(has=exported.get_by_role('heading', name='Constraint example'))
            expect(target).to_have_css('width', '240px')
            expect(target).to_have_css('height', '145px')
            browser.close()

    def test_generated_banner_background_and_logo_are_reviewed_and_exported(self):
        from test_ai_images import provider_response
        from test_image_processing import raster_fixture

        images = [raster_fixture((0, 72, 250, 160)), raster_fixture((20, 130, 30, 250)),
                  raster_fixture((220, 30, 170, 125))]
        names = [sha256(image).hexdigest() + '.png' for image in images]
        answers = [provider_response('gemini', images[0]), provider_response('openai', images[1]),
                   provider_response('openai', images[2])]
        with (TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools,
              patch('ai_content.request', side_effect=answers) as provider):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#blocks button').nth(1).click()
            hero = page.frame_locator('#preview').locator('.hero')

            def create_draft(modal, index, provider_id, purpose, title):
                modal.get_by_label('Провайдер изображений', exact=True).select_option(provider_id)
                expect(modal.get_by_label('Назначение изображения', exact=True)).to_have_value(purpose)
                modal.get_by_label('Модель изображения').fill('test-model')
                modal.get_by_label('Ключ API изображений').fill('sample-test-key')
                modal.get_by_label('Описание для генерации').fill('Geometric editorial graphic')
                trigger = modal.get_by_role('button', name='Сгенерировать', exact=True)
                if index == 0:
                    trigger.click()
                    expect(modal.get_by_text('Подтвердите отправку описания и возможную оплату запроса.')).to_be_visible()
                    provider.assert_not_called()
                modal.get_by_label('Разрешаю отправку описания', exact=False).check()
                trigger.click()
                preview = modal.get_by_role('img', name='Предпросмотр сгенерированного изображения')
                self.assertEqual(preview.evaluate('async el => { await el.decode(); return el.naturalWidth; }'), 96)
                self.assertFalse((server.store.assets / names[index]).exists())
                modal.get_by_label('Название копии').fill(title)
                modal.get_by_label('Права на использование копии').fill('Author approval')

            page.get_by_role('button', name='Медиатека', exact=True).click()
            media = page.get_by_role('dialog', name='Медиатека')
            media.get_by_text('Сгенерировать изображение с ИИ', exact=True).click()
            media.get_by_label('Назначение изображения', exact=True).select_option('banner')
            create_draft(media, 0, 'gemini', 'banner', 'Generated Banner')
            media.get_by_role('button', name='Сохранить в медиатеку').click()
            card = media.locator('.media-card').filter(has_text='Generated Banner')
            card.get_by_text('Источник и данные о правах').click()
            expect(card.get_by_label('Источник')).to_have_value('Google Gemini · test-model · Баннер')
            expect(card.get_by_label('Права использования')).to_have_value('Author approval')
            card.get_by_role('button', name='В выбранный блок').click()
            expect(hero.locator('img')).to_have_attribute('src', '/assets/' + names[0])

            page.get_by_role('button', name='Фон', exact=True).click()
            page.get_by_label('Устройство фона').select_option('desktop')
            page.get_by_role('button', name='Добавить слой').click()
            layer = page.locator('.background-stack > details').last
            layer.get_by_label('Тип слоя').select_option('image')
            layer.get_by_role('button', name='Сгенерировать фоновое изображение').click()
            background = page.get_by_role('dialog', name='Фоновое изображение')
            create_draft(background, 1, 'openai', 'background', 'Generated Background')
            background.get_by_role('button', name='Сохранить в медиатеку').click()
            expect(background).to_be_hidden()
            expect(hero.locator('[data-bg-device="desktop"]').last).to_have_css(
                'background-image', f'url("http://127.0.0.1:{server.server_port}/assets/{names[1]}")')

            page.get_by_role('button', name='Дизайн', exact=True).click()
            page.get_by_role('button', name='Логотип сайта').click()
            logo = page.get_by_role('dialog', name='Логотип сайта')
            logo.get_by_text('Сгенерировать логотип с ИИ', exact=True).click()
            create_draft(logo, 2, 'openai', 'logo', 'Generated Mark')
            logo.get_by_role('button', name='Сохранить и выбрать для логотипа').click()
            expect(logo.locator('.logo-image-preview')).to_have_attribute('src', '/assets/' + names[2])
            logo.get_by_role('button', name='Применить логотип').click()
            header = page.frame_locator('#preview').locator('header .site-logo img')
            expect(header).to_have_attribute('src', '/assets/' + names[2])
            self.assertEqual(provider.call_count, 3)
            self.assertEqual(provider.call_args.args[-1]['background'], 'transparent')
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(download.value.path()) as website:
                for name, raw in zip(names, images):
                    self.assertEqual(website.read('assets/' + name), raw)
            page.reload()
            expect(header).to_have_attribute('src', '/assets/' + names[2])
            expect(hero.locator('img')).to_have_attribute('src', '/assets/' + names[0])
            browser.close()

    def test_visual_alt_draft_is_reviewed_and_exported(self):
        from io import BytesIO

        from PIL import Image

        description = 'Самолёт над облаками.'
        response = {'status': 'completed', 'output': [{'type': 'message', 'content': [
            {'type': 'output_text', 'text': description}]}]}
        with (TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools,
              patch('ai_content.request', return_value=response) as provider):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#blocks button').nth(1).click()
            image = page.frame_locator('#preview').locator('.hero img')
            original = image.get_attribute('alt')
            page.get_by_role('button', name='AI-редактор', exact=True).click()
            dialog = page.get_by_role('dialog', name='AI-редактор')
            dialog.get_by_role('combobox', name='Действие', exact=True).select_option('describe_image')
            expect(dialog.get_by_role('combobox', name='Поле', exact=True)).to_have_value('alt')
            expect(dialog.get_by_role('img', name='Изображение выбранного блока')).to_be_visible()
            dialog.get_by_label('Модель', exact=True).fill('test-vision')
            dialog.get_by_label('Ключ API', exact=True).fill('sample-test-key')
            generate = dialog.get_by_role('button', name='Сгенерировать черновик')
            generate.click()
            expect(dialog.get_by_text('Подтвердите отправку данных и возможную оплату запроса.')).to_be_visible()
            provider.assert_not_called()
            dialog.get_by_label('Ключ API', exact=True).fill('sample-test-key')
            dialog.get_by_label('Разрешаю отправку копии изображения', exact=False).check()
            generate.click()
            expect(dialog.get_by_label('Черновик', exact=True)).to_have_value(description)
            expect(image).to_have_attribute('alt', original)
            data = provider.call_args.args[-1]
            uri = data['input'][0]['content'][1]['image_url']
            with Image.open(BytesIO(b64decode(uri.split(',', 1)[1]))) as jpeg:
                self.assertEqual(jpeg.format, 'JPEG')
                self.assertLessEqual(max(jpeg.size), 768)
            dialog.get_by_role('button', name='Применить выбранный черновик').click()
            expect(image).to_have_attribute('alt', description)
            page.reload()
            expect(image).to_have_attribute('alt', description)
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(download.value.path()) as website:
                self.assertIn(f'alt="{description}"'.encode(), website.read('index.html'))
            browser.close()

    def test_media_library_batch_crops_and_exports_avif_copies(self):
        from test_image_processing import raster_fixture

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            origin = f'http://127.0.0.1:{server.server_port}'
            page.goto(origin)
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_label('Тип блока').select_option('image')
            page.locator('#add').click()
            page.get_by_role('button', name='Медиатека', exact=True).click()
            modal = page.get_by_role('dialog', name='Медиатека')
            source_file = modal.get_by_label('Файл с компьютера')
            first = raster_fixture()
            for name, raw in [('first.png', first), ('second.png', raster_fixture((0, 192, 60, 210)))]:
                source_file.set_input_files({'name': name, 'mimeType': 'image/png', 'buffer': raw})
                modal.get_by_role('button', name='Импортировать файл').click()
                card = modal.locator('.media-card').filter(has_text=name)
                expect(card).to_be_visible()
                card.get_by_label('Выбрать для обработки').check()
                if name == 'first.png':
                    card.get_by_text('Источник и данные о правах').click()
                    card.get_by_label('Источник').fill('Studio artist')
                    card.get_by_label('Права использования').fill('Public export permitted')
                    card.get_by_role('button', name='Сохранить сведения').click()
                    expect(card.locator('details')).not_to_have_attribute('open', '')
            modal.get_by_text('Обработка изображений · 2 из 8', exact=True).click()
            modal.get_by_label('Формат копии').select_option('avif')
            modal.get_by_label('Пропорции обрезки').select_option('square')
            modal.get_by_label('Фокус обрезки').select_option('right')
            modal.get_by_label('Длинная сторона, px').fill('40')
            modal.get_by_role('button', name='Сохранить обработанные копии').click()
            expect(modal.get_by_text('Обработано изображений — 2.', exact=True)).to_be_visible()
            expect(modal.locator('.media-card')).to_have_count(2)
            copy = modal.locator('.media-card').filter(has_text='first.png · AVIF')
            expect(copy).to_contain_text('40 × 40 px')
            copy.get_by_text('Источник и данные о правах').click()
            expect(copy.get_by_label('Источник')).to_have_value('Studio artist')
            expect(copy.get_by_label('Права использования')).to_have_value('Public export permitted')
            asset = copy.get_by_role('link', name='Открыть оригинал').get_attribute('href')
            relative_asset = asset.removeprefix('/')
            self.assertTrue(asset.endswith('.avif'))
            expect(copy.get_by_role('img')).to_have_attribute('src', '/api/media-library/thumbnail/' + asset.rsplit('/', 1)[-1])
            response = page.request.get(origin + asset)
            self.assertEqual(response.headers['content-type'], 'image/avif')
            raw = response.body()
            self.assertEqual((server.store.assets / (sha256(first).hexdigest() + '.png')).read_bytes(), first)
            copy.get_by_role('button', name='В выбранный блок').click()
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(download.value.path()) as website:
                self.assertEqual(website.read(relative_asset), raw)
            exported = open_exported_page(browser, download.value.path(), 390)
            preview = exported.locator(f'img[src="{relative_asset}"]')
            load = 'async el => { el.parentElement.scrollIntoView(); await el.decode(); return el.naturalWidth; }'
            self.assertEqual(preview.evaluate(load), 40)
            page.reload()
            self.assertEqual(page.frame_locator('#preview').locator(f'img[src="{asset}"]').evaluate(load), 40)
            with page.expect_download() as backup:
                page.get_by_role('button', name='Резервная копия', exact=True).click()
            page.locator('#backup-file').set_input_files({'name': 'avif-backup.zip', 'mimeType': 'application/zip',
                                                          'buffer': Path(backup.value.path()).read_bytes()})
            expect(page.locator('#name')).to_have_text('Aviamasters — восстановлен')
            self.assertEqual(page.frame_locator('#preview').locator(f'img[src="{asset}"]').evaluate(load), 40)
            browser.close()

    def test_svg_media_import_assignment_backup_and_export(self):
        from test_svg_media import DRAWING
        from svg_media import canonical_svg

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            origin = f'http://127.0.0.1:{server.server_port}'
            page.goto(origin)
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_label('Тип блока').select_option('image')
            page.locator('#add').click()
            page.get_by_role('button', name='Медиатека', exact=True).click()
            modal = page.get_by_role('dialog', name='Медиатека')
            file = modal.get_by_label('Файл с компьютера')
            upload = modal.get_by_role('button', name='Импортировать файл')
            file.set_input_files({'name': 'active.svg', 'mimeType': 'image/svg+xml',
                                  'buffer': b'<svg><script>throw 1</script></svg>'})
            upload.click()
            expect(modal.get_by_text('SVG должен содержать только статические фигуры')).to_be_visible()
            file.set_input_files({'name': 'drawing.svg', 'mimeType': 'image/svg+xml', 'buffer': DRAWING})
            upload.click()
            card = modal.locator('.media-card').filter(has_text='drawing.svg')
            image = card.get_by_role('img', name='drawing.svg')
            expect(image).to_be_visible()
            svg = canonical_svg(DRAWING)
            filename = sha256(svg).hexdigest() + '.svg'
            expect(image).to_have_attribute('src', '/assets/' + filename)
            asset = page.request.get(origin + '/assets/' + filename)
            self.assertEqual(asset.headers['content-type'], 'image/svg+xml')
            self.assertIn('sandbox', asset.headers['content-security-policy'])
            card.get_by_text('Источник и данные о правах').click()
            card.get_by_label('Источник').fill('Original drawing')
            card.get_by_label('Права использования').fill('Free to publish')
            card.get_by_role('button', name='Сохранить сведения').click()
            expect(card.locator('details')).not_to_have_attribute('open', '')
            card.get_by_text('Источник и данные о правах').click()
            expect(card.get_by_label('Права использования')).to_have_value('Free to publish')
            card.get_by_role('button', name='В выбранный блок').click()
            preview = page.frame_locator('#preview').locator('img[src="/assets/' + filename + '"]')
            load = 'async el => { el.parentElement.scrollIntoView(); await el.decode(); return el.naturalWidth; }'
            self.assertEqual(preview.evaluate(load), 20)
            with page.expect_download() as backup:
                page.get_by_role('button', name='Резервная копия', exact=True).click()
            page.locator('#backup-file').set_input_files({'name': 'drawing-backup.zip', 'mimeType': 'application/zip',
                                                          'buffer': Path(backup.value.path()).read_bytes()})
            expect(page.locator('#name')).to_have_text('Aviamasters — восстановлен')
            self.assertEqual(preview.evaluate(load), 20)
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(download.value.path()) as website:
                self.assertEqual(website.read('assets/' + filename), svg)
            exported = open_exported_page(browser, download.value.path(), 390)
            drawing = exported.locator('img[src="assets/' + filename + '"]')
            self.assertEqual(drawing.evaluate(load), 20)
            browser.close()

    def test_local_font_import_license_coverage_and_published_preview(self):
        from test_site_fonts import example_font

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_role('button', name='Дизайн', exact=True).click()
            page.get_by_role('button', name='Локальные шрифты', exact=True).click()
            modal = page.get_by_role('dialog', name='Локальные шрифты')
            sample = example_font('woff2')
            filename = sha256(sample).hexdigest() + '.woff2'
            modal.get_by_label('Загрузить файл шрифта').set_input_files(
                {'name': 'studio.woff2', 'mimeType': 'font/woff2', 'buffer': sample})
            expect(modal.get_by_text('Studio Test · WOFF2 · 2 символов')).to_be_visible()
            add = modal.get_by_role('button', name='Добавить или заменить начертание')
            expect(add).to_be_disabled()
            modal.get_by_label('Текст проверки шрифта').fill('A Б В')
            modal.get_by_role('button', name='Проверить символы и показать шрифт').click()
            expect(modal.get_by_text('Символы для резервного шрифта: В')).to_be_visible()
            expect(modal.locator('.font-sample')).to_have_text('A Б В')
            modal.get_by_label('Лицензия шрифта').fill('Original test fixture')
            modal.get_by_label('Разрешено распространять на сайте').check()
            add.click()
            modal.get_by_label('Резервное семейство', exact=True).select_option('serif')
            modal.get_by_role('button', name='Применить шрифты').click()
            frame = page.frame_locator('#preview')
            body = frame.locator('body')
            expect(body).to_have_css('font-family', '"Studio Custom", Georgia, serif')
            self.assertEqual(body.evaluate("async () => (await document.fonts.load('16px \"Studio Custom\"', 'AБ')).length"), 1)
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(download.value.path()) as archive:
                self.assertEqual(archive.read('assets/' + filename), sample)
            published = open_exported_page(browser, download.value.path(), 390)
            expect(published.locator('body')).to_have_css('font-family', '"Studio Custom", Georgia, serif')
            self.assertEqual(published.evaluate("async () => (await document.fonts.load('16px \"Studio Custom\"', 'AБ')).length"), 1)
            browser.close()

    def test_google_font_license_and_offline_export(self):
        from google_fonts import FAMILIES
        from test_site_fonts import GOOGLE_TEST_LICENSE, mock_google_resource

        with (TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools,
              patch.dict(FAMILIES, ptsans=('PT Sans', sha256(GOOGLE_TEST_LICENSE).hexdigest())),
              patch('google_fonts.fetch_resource', side_effect=mock_google_resource) as fetch):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Дизайн', exact=True).click()
            page.get_by_role('button', name='Локальные шрифты', exact=True).click()
            modal = page.get_by_role('dialog', name='Локальные шрифты')
            modal.get_by_label('Семейство Google Fonts', exact=True).select_option('ptsans')
            download_font = modal.get_by_role('button', name='Загрузить из Google Fonts')
            modal.get_by_label('Вес шрифта', exact=True).select_option('300')
            expect(download_font).to_be_disabled()
            modal.get_by_label('Вес шрифта', exact=True).select_option('400')
            download_font.click()
            expect(modal.get_by_label('Лицензия шрифта', exact=True)).to_have_value('SIL Open Font License 1.1')
            modal.get_by_text('Полный текст лицензии', exact=True).click()
            expect(modal.get_by_text('Original fixture copyright', exact=False)).to_be_visible()
            expect(modal.get_by_role('link', name='Источник Google Fonts')).to_be_visible()
            add = modal.get_by_role('button', name='Добавить или заменить начертание')
            expect(add).to_be_disabled()
            modal.get_by_label('Разрешено распространять на сайте').check()
            add.click()
            modal.get_by_role('button', name='Создать копию WOFF2').click()
            expect(modal.get_by_text('WOFF2 ·', exact=False)).to_be_visible()
            origin_font = next(server.store.assets.glob('*.ttf'))
            compressed_font = next(server.store.assets.glob('*.woff2'))
            self.assertLess(compressed_font.stat().st_size, origin_font.stat().st_size)
            modal.get_by_role('button', name='Применить шрифты').click()
            expect(page.frame_locator('#preview').locator('body')).to_have_css('font-family', '"Studio Custom", system-ui, sans-serif')
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(download.value.path()) as archive:
                self.assertIn(GOOGLE_TEST_LICENSE, archive.read('FONT-LICENSES.txt'))
                self.assertIn('assets/' + compressed_font.name, archive.namelist())
                self.assertNotIn('assets/' + origin_font.name, archive.namelist())
            exported = open_exported_page(browser, download.value.path(), 390)
            self.assertEqual(exported.evaluate("async () => (await document.fonts.load('16px \"Studio Custom\"', 'AБ')).length"), 1)
            page.reload()
            page.get_by_role('button', name='Дизайн', exact=True).click()
            page.get_by_role('button', name='Локальные шрифты', exact=True).click()
            expect(modal.get_by_label('Начертание проекта', exact=True).locator('option')).to_have_text('PT Sans · 400 · обычный')
            self.assertEqual(fetch.call_count, 2)
            browser.close()

    def test_social_profiles_and_raster_vector_favicons_survive_export(self):
        from backup import make_backup, restore_backup
        from favicons import png_size
        from presets import block, project

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            site = project('Sharing test', 'Fallback description', '#112233', '#6644aa', [block('hero', 'Sharing')])
            saved = server.store.create(dict(site, base='https://example.org'))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            choose = page.get_by_role('button', name='Sharing test', exact=True)
            choose.click()
            expect(page.locator('#name')).to_have_text('Sharing test')
            page.get_by_role('button', name='SEO', exact=True).click()
            page.get_by_text('Соцсети и favicon', exact=True).click()
            page.get_by_label('Заголовок карточки').fill('Local <card>')
            page.get_by_label('Описание карточки').fill('Share description')
            page.get_by_label('Alt изображения карточки').fill('Sample cover')
            photo = Path(__file__).resolve().parents[1] / 'web/assets/avia.webp'
            page.get_by_label('Изображение карточки', exact=True).set_input_files(photo)
            card = page.locator('.social-card')
            expect(card.locator('img')).to_have_attribute('alt', 'Sample cover')
            platform = page.get_by_label('Платформа предпросмотра карточки')
            expect(card).to_have_attribute('data-platform', 'telegram')
            platform.select_option('facebook')
            expect(card).to_have_attribute('data-platform', 'facebook')
            platform.select_option('x')
            page.get_by_label('Формат карточки X', exact=True).select_option('summary')
            expect(card).to_have_attribute('data-card', 'summary')
            expect(card).to_contain_text('example.org')
            page.get_by_label('Создать favicon для сайта из изображения').set_input_files(photo)
            expect(page.get_by_role('img', name='Favicon сайта')).to_be_visible()
            with page.expect_download() as first:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(first.value.path()) as archive:
                self.assertEqual(png_size(archive.read('favicon-16.png')), (16, 16))
                self.assertEqual(png_size(archive.read('favicon-32.png')), (32, 32))
                self.assertEqual(png_size(archive.read('favicon-48.png')), (48, 48))
                self.assertEqual(png_size(archive.read('apple-touch-icon.png')), (180, 180))
                self.assertEqual(unpack('<HHH', archive.read('favicon.ico')[:6]), (0, 1, 3))
                self.assertIn(b'data:image/png;base64,', archive.read('favicon.svg'))
                html = archive.read('index.html')
                self.assertIn(b'name="twitter:card" content="summary"', html)
                self.assertIn(b'content="Local &lt;card&gt;"', html)
                self.assertIn(b'rel="apple-touch-icon" sizes="180x180"', html)
            page.get_by_role('button', name='Создать favicon из значка').click()
            dialog = page.get_by_role('dialog', name='Значок favicon')
            dialog.get_by_label('Значок favicon', exact=True).select_option('check')
            dialog.get_by_label('Цвет значка favicon', exact=True).fill('#aabbdd')
            dialog.get_by_role('button', name='Создать набор значков').click()
            expect(dialog).to_be_hidden()
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            with page.expect_download() as second:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(second.value.path()) as archive:
                svg = archive.read('favicon.svg')
                self.assertIn(b'<path', svg)
                self.assertIn(b'stroke="#aabbdd"', svg)
                self.assertNotIn(b'data:image/png', svg)
                ico = archive.read('favicon.ico')
                for index, size in enumerate((16, 32, 48)):
                    width, height, _, _, _, _, length, offset = unpack('<BBBBHHII', ico[6 + 16 * index:22 + 16 * index])
                    self.assertEqual((width, height), (size, size))
                    self.assertEqual(png_size(ico[offset:offset + length]), (size, size))
            page.reload()
            choose.click()
            expect(page.locator('#name')).to_have_text('Sharing test')
            page.get_by_role('button', name='SEO', exact=True).click()
            expect(page.get_by_label('Формат карточки X', exact=True)).to_have_value('summary')
            project_data = server.store.get(saved['id'])
            self.assertEqual(project_data['favicon_vector'], {'symbol': 'check', 'color': '#aabbdd'})
            restored = restore_backup(make_backup(project_data, server.store.assets), server.store)
            self.assertEqual(restored['favicon_sizes'], project_data['favicon_sizes'])
            self.assertEqual(restored['favicon_vector'], project_data['favicon_vector'])
            browser.close()

    def test_background_video_plays_only_while_visible_and_motion_is_enabled(self):
        from presets import block, project

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            banner = block('hero', 'Video background')
            below = [block('text', str(index), 'Continue scrolling') for index in range(14)]
            server.store.create(project('Video layers', '', '#112233', '#6644aa', [banner, *below]))
            sample = Path(__file__).with_name('fixtures') / 'background-sample.mp4'
            filename = sha256(sample.read_bytes()).hexdigest() + '.mp4'
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True, reduced_motion='no-preference')
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Video layers', exact=True).click()
            expect(page.locator('#name')).to_have_text('Video layers')
            page.get_by_role('button', name='Фон', exact=True).click()
            page.get_by_label('Устройство фона').select_option('desktop')
            page.get_by_role('button', name='Добавить слой').click()
            page.get_by_label('Тип слоя').select_option('video')
            page.get_by_label('Видео слоя').set_input_files(sample)
            preview = page.frame_locator('#preview').locator('.studio-bg-video')
            expect(preview).to_have_attribute('data-bg-playing', '')
            self.assertTrue(preview.evaluate('(video) => video.muted && video.loop && video.videoWidth === 32'))
            page.get_by_role('button', name='Смартфон', exact=True).click()
            expect(preview).not_to_have_attribute('data-bg-playing', '')
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(download.value.path()) as site:
                self.assertIn('assets/' + filename, site.namelist())
                self.assertIn('site-motion.js', site.namelist())
            published = open_exported_page(browser, download.value.path(), 390, reduced_motion='no-preference')
            video = published.locator('.studio-bg-video')
            expect(video).to_be_hidden()
            self.assertIsNone(video.get_attribute('src'))
            published.set_viewport_size({'width': 1366, 'height': 900})
            expect(video).to_have_attribute('data-bg-playing', '')
            published.evaluate('scrollTo(0, 1000)')
            expect(video).not_to_have_attribute('data-bg-playing', '')
            self.assertTrue(video.evaluate('(el) => el.paused'))
            published.evaluate('scrollTo(0, 0)')
            expect(video).to_have_attribute('data-bg-playing', '')
            published.evaluate("""() => {
                Object.defineProperty(navigator.connection, 'saveData', {value: true, configurable: true});
                navigator.connection.dispatchEvent(new Event('change'));
            }""")
            expect(video).not_to_have_attribute('data-bg-playing', '')
            self.assertIsNone(video.get_attribute('src'))
            published.evaluate("""() => {
                delete navigator.connection.saveData;
                navigator.connection.dispatchEvent(new Event('change'));
            }""")
            expect(video).to_have_attribute('data-bg-playing', '')
            published.emulate_media(reduced_motion='reduce')
            expect(video).not_to_have_attribute('data-bg-playing', '')
            self.assertTrue(video.evaluate('(el) => el.paused'))
            expect(published.get_by_role('heading', name='Video background')).to_be_visible()
            reduced = open_exported_page(browser, download.value.path(), 1366, reduced_motion='reduce')
            self.assertIsNone(reduced.locator('.studio-bg-video').get_attribute('src'))
            browser.close()

    def test_mobile_video_uses_lighter_file_and_defers_both_variants_until_playback(self):
        from backup import make_backup, restore_backup
        from presets import block, project
        from render import mobile_performance

        sample = (Path(__file__).with_name('fixtures') / 'background-sample.mp4').read_bytes()
        original = sample + b'\x00\x00\x01\x08free' + bytes(256)
        large = sha256(original).hexdigest() + '.mp4'
        small = sha256(sample).hexdigest() + '.mp4'
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            (server.store.assets / large).write_bytes(original)
            video_block = block('video', 'Test clip', image=large)
            saved = server.store.create(project('Mobile video', '', '#112233', '#6644aa', [video_block]))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1366, 'height': 900}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}', wait_until='networkidle')
            page.get_by_role('button', name='Mobile video', exact=True).click()
            page.get_by_role('button', name='Смартфон', exact=True).click()
            page.get_by_role('button', name='Адаптивность', exact=True).click()
            page.get_by_label('Загрузить MP4 для смартфона').set_input_files(
                {'name': 'mobile.mp4', 'mimeType': 'video/mp4', 'buffer': sample})
            expect(page.get_by_role('button', name='Убрать мобильную копию видео')).to_be_visible()
            expect(page.locator('#status')).to_contain_text('Сохранено')
            loaded = server.store.get(saved['id'])
            self.assertEqual(loaded['blocks'][0]['image'], large)
            self.assertEqual(loaded['blocks'][0]['mobile_video'], small)
            self.assertEqual(mobile_performance(loaded, server.store.assets)['totals']['video'], len(sample))
            restored = restore_backup(make_backup(loaded, server.store.assets), server.store)
            self.assertEqual(restored['blocks'][0]['mobile_video'], small)
            page.reload(wait_until='networkidle')
            page.get_by_role('button', name='Mobile video', exact=True).click()
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(download.value.path()) as site:
                self.assertIn('assets/' + large, site.namelist())
                self.assertIn('assets/' + small, site.namelist())
                self.assertIn('site-order.js', site.namelist())
            for width, asset in [(390, small), (1366, large)]:
                exported = open_exported_page(browser, download.value.path(), width)
                player = exported.locator('video')
                expect(player).to_have_attribute('preload', 'none')
                self.assertEqual(player.evaluate('(video) => video.networkState'), 1)
                self.assertFalse(exported.evaluate("performance.getEntriesByType('resource').some(entry => entry.name.endsWith('.mp4'))"))
                player.evaluate('(video) => { video.muted = true; return video.play(); }')
                expect(player).to_have_js_property('currentSrc', 'https://export.example/assets/' + asset)
                exported.close()
            rotated = open_exported_page(browser, download.value.path(), 1366)
            player = rotated.locator('video')
            expect(player).to_have_js_property('currentSrc', 'https://export.example/assets/' + large)
            rotated.set_viewport_size({'width': 390, 'height': 900})
            expect(player).to_have_js_property('currentSrc', 'https://export.example/assets/' + small)
            self.assertFalse(rotated.evaluate("performance.getEntriesByType('resource').some(entry => entry.name.endsWith('.mp4'))"))
            rotated.close()
            browser.close()

    def test_mobile_video_encoder_previews_then_applies_a_smaller_clip(self):
        import json
        import subprocess

        from presets import block, project
        from video_processing import commands

        ffmpeg, ffprobe = commands()
        if not ffmpeg or not ffprobe:
            self.skipTest('Requires local FFmpeg and FFprobe')
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            sample = Path(directory) / 'clip.mp4'
            subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=960x540:rate=30',
                            '-f', 'lavfi', '-i', 'sine=frequency=720', '-t', '1', '-c:v', 'libx264', '-preset',
                            'ultrafast', '-crf', '15', '-c:a', 'aac', str(sample)], check=True, timeout=20)
            raw = sample.read_bytes()
            original = sha256(raw).hexdigest() + '.mp4'
            (server.store.assets / original).write_bytes(raw)
            saved = server.store.create(project('Video converter', '', '#112233', '#6644aa',
                                                [block('video', 'Clip with audio', image=original)]))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1366, 'height': 900})
            page.goto(f'http://127.0.0.1:{server.server_port}', wait_until='networkidle')
            page.get_by_role('button', name='Video converter', exact=True).click()
            page.get_by_role('button', name='Смартфон', exact=True).click()
            page.get_by_role('button', name='Адаптивность', exact=True).click()
            page.get_by_role('button', name='Создать лёгкую копию видео').click()
            dialog = page.get_by_role('dialog', name='Мобильная копия видео')
            apply = dialog.get_by_role('button', name='Применить мобильную копию')
            expect(apply).to_be_disabled()
            dialog.get_by_label('Профиль видео').select_option('light')
            dialog.get_by_role('button', name='Сравнить MP4').click()
            expect(dialog.get_by_role('status')).to_contain_text('КиБ →', timeout=25000)
            expect(apply).to_be_enabled()
            self.assertEqual(list(server.store.assets.glob('*.mp4')), [server.store.assets / original])
            self.assertNotIn('mobile_video', server.store.get(saved['id'])['blocks'][0])
            player = dialog.get_by_label('Мобильная копия', exact=True)
            player.evaluate('(video) => { video.muted = true; return video.play(); }')
            expect(player).to_have_js_property('videoWidth', 480)
            apply.click()
            expect(dialog).to_be_hidden()
            video = server.store.get(saved['id'])['blocks'][0]
            self.assertEqual(video['image'], original)
            mobile = server.store.assets / video['mobile_video']
            self.assertLess(mobile.stat().st_size, len(raw))
            probe = subprocess.run([ffprobe, '-v', 'error', '-select_streams', 'a', '-show_entries',
                                    'stream=codec_name,channels', '-of', 'json', str(mobile)],
                                   capture_output=True, check=True, timeout=10)
            self.assertEqual(json.loads(probe.stdout)['streams'], [{'codec_name': 'aac', 'channels': 1}])
            browser.close()

    def test_site_logo_applies_to_headers_and_exports_uploaded_asset(self):
        from presets import block, project

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            site = project('Logo test', '', '#112233', '#6644aa',
                           [block('header', 'Header fallback'), block('hero', 'Content heading')])
            site['pages'] = [{'slug': 'more', 'name': 'More', 'title': 'More title', 'description': '',
                              'lang': 'en', 'blocks': [block('mobile_header', 'More fallback')]}]
            saved = server.store.create(site)
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            choose = page.get_by_role('button', name='Logo test', exact=True)
            choose.click()
            expect(page.locator('#name')).to_have_text('Logo test')
            page.get_by_role('button', name='Дизайн', exact=True).click()
            settings = page.get_by_role('button', name='Логотип сайта')
            settings.click()
            logo = page.get_by_role('dialog', name='Логотип сайта')
            logo.get_by_label('Текст логотипа').fill('Studio <North>')
            logo.get_by_label('Значок логотипа').select_option('check')
            logo.get_by_label('Высота логотипа, px').fill('56')
            logo.get_by_label('Цвет логотипа', exact=True).fill('#aaff33')
            logo.get_by_role('button', name='Сбросить цвет логотипа').click()
            expect(logo).to_be_visible()
            logo.get_by_label('Цвет логотипа', exact=True).fill('#aaff33')
            asset = Path(__file__).resolve().parents[1] / 'web/assets/avia.webp'
            logo.get_by_label('Изображение логотипа', exact=True).set_input_files(asset)
            expect(logo.locator('.logo-image-preview')).to_be_visible()
            logo.get_by_role('button', name='Применить логотип').click()
            frame = page.frame_locator('#preview')
            header = frame.locator('header .site-logo')
            expect(header).to_contain_text('Studio <North>')
            expect(header).to_have_css('color', 'rgb(170, 255, 51)')
            expect(header.locator('img')).to_have_attribute('height', '56')
            self.assertAlmostEqual(header.locator('img').evaluate('img => parseFloat(getComputedStyle(img).height)'),
                                   56, delta=.2)
            expect(header.locator('img')).to_have_attribute('alt', '')
            expect(header.locator('svg')).to_have_attribute('aria-hidden', 'true')
            page.locator('#pages').select_option('more')
            expect(frame.locator('header.mobile_header .site-logo')).to_contain_text('Studio <North>')
            page.reload()
            choose.click()
            expect(header).to_contain_text('Studio <North>')
            filename = server.store.get(saved['id'])['logo']['asset']
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(download.value.path()) as exported:
                self.assertIn('assets/' + filename, exported.namelist())
                for name in ('index.html', 'more.html'):
                    markup = exported.read(name).decode()
                    self.assertIn('Studio &lt;North&gt;', markup)
                    self.assertIn(f'assets/{filename}', markup)
            page.get_by_role('button', name='Дизайн', exact=True).click()
            settings.click()
            logo.get_by_role('button', name='Вернуть заголовок шапки').click()
            expect(frame.locator('header strong')).to_have_text('Header fallback')
            page.get_by_role('button', name='Отменить правку').click()
            expect(header).to_contain_text('Studio <North>')
            browser.close()

    def test_background_layers_presets_parallax_and_mobile_export(self):
        from presets import block, project

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            banner = block('hero', 'Foreground text')
            sections = [block('text', f'Section {index}', 'More content') for index in range(14)]
            saved = server.store.create(project('Background test', '', '#112233', '#6644aa', [banner, *sections]))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            choose = page.get_by_role('button', name='Background test', exact=True)
            choose.click()
            expect(page.locator('#name')).to_have_text('Background test')
            page.get_by_role('button', name='Фон', exact=True).click()
            device = page.get_by_label('Устройство фона')
            preset = page.get_by_label('Фоновый пресет')
            apply = page.get_by_role('button', name='Заменить слои пресетом')
            page.get_by_role('button', name='Смартфон', exact=True).click()
            preset.select_option('Crash Miner')
            apply.click()
            selector = f'[data-block="{banner["id"]}"]'
            frame = page.frame_locator('#preview')
            mobile = frame.locator(selector + ' [data-bg-device="mobile"]')
            expect(mobile).to_have_count(2)
            self.assertIn('/assets/crash.webp', mobile.first.evaluate('el => getComputedStyle(el).backgroundImage'))
            expect(mobile.nth(1)).to_have_css('opacity', '0.56')
            page.get_by_role('button', name='Вперёд · Слой 1').click()
            expect(mobile.first).to_have_css('opacity', '0.56')
            page.get_by_role('button', name='Отменить правку').click()
            expect(mobile.first).to_have_css('opacity', '1')

            device.select_option('desktop')
            preset.select_option('Falling Pickaxe')
            apply.click()
            first = page.locator('.background-stack details').first
            first.get_by_label('Движение слоя').select_option('parallax')
            first.get_by_label('Амплитуда слоя, px').fill('36')
            first.get_by_label('Яркость слоя, %').fill('82')
            first.get_by_label('Положение слоя').select_option('top')
            page.get_by_role('button', name='Добавить слой').click()
            third = page.locator('.background-stack details').nth(2)
            third.get_by_label('Тип слоя').select_option('sparks')
            third.get_by_label('Цвет слоя', exact=True).fill('#fbdc71')
            third.get_by_label('Движение слоя').select_option('drift')
            third.get_by_label('Цикл движения слоя, мс').fill('3600')
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            expect(frame.get_by_role('heading', name='Foreground text')).to_be_visible()
            desktop = frame.locator(selector + ' [data-bg-device="desktop"]')
            expect(desktop.first).to_have_attribute('data-bg-parallax', '36')
            expect(desktop.first).to_have_css('background-position', '50% 0%')
            expect(desktop.nth(2)).to_have_css('animation-name', 'studio-bg-drift')
            page.reload()
            choose.click()
            expect(page.locator('#name')).to_have_text('Background test')
            profiles = server.store.get(saved['id'])['blocks'][0]['layout']
            self.assertEqual(profiles['desktop']['background'][2]['duration'], 3600)
            self.assertEqual(profiles['mobile']['background'][0]['asset'], 'crash.webp')

            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            package = download.value.path()
            with ZipFile(package) as site:
                self.assertTrue({'assets/pickaxe.webp', 'assets/crash.webp', 'site-motion.js'} <= set(site.namelist()))
            published = open_exported_page(browser, package, 1366, reduced_motion='no-preference')
            image = published.locator(selector + ' [data-bg-device="desktop"]').first
            expect(image).to_have_css('inset', '-36px')
            old = image.evaluate('el => getComputedStyle(el).translate')
            published.evaluate('scrollTo(0, 120)')
            expect(image).not_to_have_css('translate', old)
            expect(published.get_by_role('heading', name='Foreground text')).to_be_visible()
            published.set_viewport_size({'width': 390, 'height': 900})
            expect(image).to_be_hidden()
            expect(published.locator(selector + ' [data-bg-device="mobile"]').first).to_be_visible()
            reduced = open_exported_page(browser, package, 1366, reduced_motion='reduce')
            expect(reduced.locator(selector + ' [data-bg-parallax]')).to_have_css('translate', 'none')
            expect(reduced.locator(selector + ' [data-bg-layer="2"]')).to_have_css('animation-name', 'none')
            browser.close()

    def test_animation_profiles_preset_preview_and_reduced_motion_in_export(self):
        from presets import block, project

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            intro = block('text', 'Hover action', 'Focus the link', button='Details', url='#about')
            intro['layout'] = {'desktop': {'animation': {'effect': 'glow', 'trigger': 'hover', 'duration': 3600}}}
            filler = [block('text', f'Section {index}', 'Page content') for index in range(14)]
            target = block('text', 'Animation subject', 'Visible even without motion.')
            saved = server.store.create(project('Motion test', '', '#112233', '#6644aa', [intro, *filler, target]))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            choose = page.get_by_role('button', name='Motion test', exact=True)
            choose.click()
            expect(page.locator('#name')).to_have_text('Motion test')
            page.locator('#blocks').get_by_role('button', name='Текст · Animation subject').click()
            page.get_by_role('button', name='Анимация', exact=True).click()
            device = page.get_by_label('Устройство анимации')
            device.select_option('desktop')
            page.get_by_label('Эффект анимации').select_option('slide')
            page.get_by_label('Запуск анимации').select_option('scroll')
            page.get_by_label('Плавность анимации').select_option('ease-in-out')
            page.get_by_label('Продолжительность, мс').fill('3600')
            page.get_by_label('Задержка, мс').fill('150')
            page.get_by_label('Амплитуда, px или °').fill('28')
            page.get_by_label('Повторения').fill('2')
            page.get_by_role('button', name='Применить анимацию').click()
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            selector = f'[data-block="{target["id"]}"]'
            frame = page.frame_locator('#preview')
            subject = frame.locator(selector)
            expect(subject).to_have_attribute('data-motion-watch', '')
            expect(subject).to_have_css('animation-name', 'none')
            subject.evaluate('(el) => el.scrollIntoView()')
            expect(subject).to_have_css('animation-name', 'studio-slide')
            expect(subject).to_have_css('animation-duration', '3.6s')
            expect(subject).to_have_css('animation-delay', '0.15s')
            expect(subject).to_have_css('animation-iteration-count', '2')
            page.get_by_role('button', name='Повторить предпросмотр').click()
            expect(subject).to_have_css('animation-name', 'none')
            page.get_by_role('button', name='Мои пресеты анимации').click()
            modal = page.get_by_role('dialog', name='Пресеты анимации')
            modal.get_by_label('Название пресета анимации').fill('Saved motion')
            modal.get_by_role('button', name='Сохранить как пресет').click()
            expect(modal.get_by_role('status')).to_have_text('Пресет сохранён.')
            modal.get_by_role('button', name='Закрыть').click()
            device.select_option('mobile')
            page.get_by_role('button', name='Мои пресеты анимации').click()
            expect(modal.get_by_label('Сохранённая анимация').locator('option')).to_have_text('Saved motion')
            modal.get_by_role('button', name='Применить пресет').click()
            expect(page.get_by_label('Задержка, мс')).to_have_value('150')
            page.get_by_label('Отключить эффекты на устройстве').check()
            page.get_by_role('button', name='Применить анимацию').click()
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            page.reload()
            choose.click()
            expect(page.locator('#name')).to_have_text('Motion test')
            profiles = server.store.get(saved['id'])['blocks'][-1]['layout']
            self.assertEqual(profiles['desktop']['animation']['amplitude'], 28)
            self.assertTrue(profiles['mobile']['calm'])

            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            package = download.value.path()
            exported = open_exported_page(browser, package, 1366, reduced_motion='no-preference')
            sample = exported.locator(selector)
            exported.keyboard.press('Tab')
            expect(exported.get_by_role('link', name='Details')).to_be_focused()
            expect(exported.locator(f'[data-block="{intro["id"]}"]')).to_have_css('animation-name', 'studio-glow')
            expect(sample).to_have_css('animation-name', 'none')
            sample.evaluate('(el) => el.scrollIntoView()')
            expect(sample).to_have_css('animation-name', 'studio-slide')
            exported.set_viewport_size({'width': 390, 'height': 900})
            expect(sample).to_have_css('animation-name', 'none')
            reduced = open_exported_page(browser, package, 1366, reduced_motion='reduce')
            accessible = reduced.locator(selector)
            accessible.evaluate('(el) => el.scrollIntoView()')
            expect(accessible).to_have_attribute('data-motion-visible', '')
            expect(accessible).to_have_css('animation-name', 'none')
            expect(accessible.get_by_text('Visible even without motion.')).to_be_visible()
            browser.close()

    def test_demo_activates_only_on_published_site_and_svg_survives_export(self):
        from presets import block, project

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            demo = block('demo', 'Sample demo', 'Optional interactive material')
            icon = block('svg_icon', 'Status')
            saved = server.store.create(project('Components test', '', '#112233', '#6644aa', [demo, icon]))
            provider = 'https://provider.example.com'
            embed = provider + '/embed?mode=demo'
            source = provider + '/license'
            origin = f'http://127.0.0.1:{server.server_port}'
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.route(provider + '/**', lambda route: route.abort())
            editor_requests = []
            page.on('request', lambda request: editor_requests.append(request.url) if request.url.startswith(provider) else None)
            page.goto(origin)
            choose = page.get_by_role('button', name='Components test', exact=True)
            choose.click()
            expect(page.locator('#name')).to_have_text('Components test')
            page.get_by_role('button', name='Настроить интерактивное демо').click()
            modal = page.get_by_role('dialog', name='Интерактивное демо')
            modal.get_by_label('HTTPS-адрес встраивания').fill('https://localhost/embed')
            modal.get_by_label('HTTPS-ссылка на источник').fill(source)
            modal.get_by_label('Встраивание разрешено правообладателем').check()
            apply = modal.get_by_role('button', name='Применить настройки демо')
            apply.click()
            expect(modal.get_by_role('status')).to_contain_text('HTTPS-адрес на публичном домене')
            modal.get_by_label('HTTPS-адрес встраивания').fill(embed)
            modal.get_by_label('Подпись источника или лицензии').fill('Source <approved by owner>')
            apply.click()
            expect(modal).to_be_hidden()
            frame = page.frame_locator('#preview')
            expect(frame.get_by_text('Демонстрация запускается на экспортированном сайте.')).to_be_visible()
            expect(frame.get_by_role('link', name='Открыть у источника')).to_have_attribute('href', source)
            expect(frame.locator('.demo iframe')).to_have_count(0)
            self.assertEqual(editor_requests, [])

            page.locator('#blocks').get_by_role('button', name='SVG-значок · Status').click()
            page.get_by_label('Символ значка').select_option('shield')
            page.get_by_label('Размер значка, px').fill('64')
            page.get_by_label('Цвет значка', exact=True).fill('#739acc')
            page.get_by_label('Описание значка для чтения').fill('Verified symbol')
            expect(frame.get_by_role('img', name='Verified symbol')).to_have_attribute('width', '64')
            expect(frame.get_by_role('img', name='Verified symbol')).to_have_attribute('stroke', '#739acc')
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            page.reload()
            choose.click()
            expect(frame.get_by_role('img', name='Verified symbol')).to_be_visible()
            settings = server.store.get(saved['id'])['blocks']
            self.assertEqual(settings[0]['demo']['embed'], embed)
            self.assertEqual(settings[1]['icon']['name'], 'shield')

            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            package = download.value.path()
            exported = open_exported_page(browser, package, 390)
            exported.route(embed, lambda route: route.fulfill(body='<main>Interactive sample</main>', content_type='text/html'))
            requests = []
            exported.on('request', lambda request: requests.append(request.url) if request.url.startswith(provider) else None)
            exported.reload()
            start = exported.get_by_role('button', name='Запустить демо')
            expect(start).to_be_visible()
            expect(exported.locator('iframe')).to_have_count(0)
            self.assertEqual(requests, [])
            expect(exported.get_by_text('Source <approved by owner>', exact=True)).to_be_visible()
            expect(exported.get_by_role('img', name='Verified symbol')).to_have_attribute('width', '64')
            start.press('Enter')
            player = exported.locator('.demo iframe')
            expect(player).to_have_attribute('sandbox', 'allow-scripts')
            expect(player).to_have_attribute('referrerpolicy', 'no-referrer')
            expect(exported.frame_locator('.demo iframe').get_by_text('Interactive sample')).to_be_visible()
            self.assertEqual(requests, [embed])
            stop = exported.get_by_role('button', name='Закрыть демо')
            expect(stop).to_have_attribute('aria-expanded', 'true')
            stop.press('Enter')
            expect(player).to_have_count(0)

            static = open_exported_page(browser, package, 390, java_script_enabled=False)
            expect(static.get_by_role('button', name='Запустить демо')).to_have_count(0)
            expect(static.get_by_role('link', name='Открыть у источника')).to_have_attribute('href', source)
            browser.close()

    def test_theme_and_local_link_states_gradient_and_position_survive_export(self):
        from presets import block, project

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            target = block('text', 'Details', 'Details paragraph')
            styled = block('text', 'Styled', 'Opening paragraph', button='Read details', url='#block-' + target['id'])
            more = [block('text', 'Section ' + str(number), 'More content') for number in range(15)]
            saved = server.store.create(project('Appearance test', '', '#112233', '#6644aa', [styled, target, *more]))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            choose = page.get_by_role('button', name='Appearance test', exact=True)
            choose.click()
            expect(page.locator('#name')).to_have_text('Appearance test')
            page.get_by_role('button', name='Дизайн', exact=True).click()
            page.get_by_label('Шрифт сайта', exact=True).select_option('mono')
            page.get_by_label('Цвет текста сайта', exact=True).fill('#f3be89')
            page.get_by_label('Цвет абзацев сайта', exact=True).fill('#c8d9ef')
            page.get_by_label('Цвет ссылок сайта при наведении', exact=True).fill('#a1b2c3')
            page.get_by_label('Цвет фокуса ссылок сайта', exact=True).fill('#bcd123')
            frame = page.frame_locator('#preview')
            edited = frame.locator(f'[data-block="{styled["id"]}"]')
            sibling = frame.locator(f'[data-block="{target["id"]}"]')
            expect(sibling.locator('p')).to_have_css('color', 'rgb(200, 217, 239)')
            expect(sibling.locator('h2')).to_have_css('color', 'rgb(243, 190, 137)')
            expect(sibling.locator('h2')).to_have_css('font-family', 'ui-monospace, monospace')

            page.get_by_role('button', name='Смартфон', exact=True).click()
            page.get_by_role('button', name='Адаптивность', exact=True).click()
            page.get_by_text('Оформление блока', exact=True).click()
            page.get_by_label('Цвет текста', exact=True).fill('#ffffff')
            page.get_by_label('Линейный градиент').check()
            page.get_by_label('Начальный цвет градиента', exact=True).fill('#123456')
            page.get_by_label('Конечный цвет градиента', exact=True).fill('#456789')
            page.get_by_label('Угол градиента, °').fill('80')
            position = page.get_by_label('Позиционирование блока')
            position.select_option('relative')
            page.get_by_label('Вертикальное смещение блока, px').fill('-6')
            expect(edited).to_have_css('position', 'relative')
            expect(edited).to_have_css('inset-block-start', '-6px')
            position.select_option('sticky')
            page.get_by_label('Отступ при закреплении, px').fill('24')
            page.get_by_text('Состояния ссылок', exact=True).click()
            page.get_by_label('Цвет при наведении', exact=True).fill('#ffdd99')
            page.get_by_label('Подчёркивать при наведении').check()
            page.get_by_label('Цвет индикатора фокуса', exact=True).fill('#99ccff')
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            expect(edited).to_have_css('position', 'sticky')
            expect(edited).to_have_css('background-image', 'linear-gradient(80deg, rgb(18, 52, 86), rgb(69, 103, 137))')
            expect(edited.locator('p')).to_have_css('color', 'rgb(255, 255, 255)')
            expect(sibling.locator('p')).to_have_css('color', 'rgb(200, 217, 239)')
            self.assertEqual(server.store.get(saved['id'])['theme_style']['font'], 'mono')
            page.reload()
            choose.click()
            expect(page.locator('#name')).to_have_text('Appearance test')
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            exported = open_exported_page(browser, download.value.path(), 390)
            block_on_site = exported.locator(f'[data-block="{styled["id"]}"]')
            link = exported.get_by_role('link', name='Read details')
            link.hover()
            expect(link).to_have_css('color', 'rgb(255, 221, 153)')
            expect(link).to_have_css('text-decoration-line', 'underline')
            exported.keyboard.press('Tab')
            expect(link).to_be_focused()
            expect(link).to_have_css('outline-color', 'rgb(153, 204, 255)')
            expect(link).to_have_css('outline-width', '2px')
            exported.evaluate('scrollTo(0, 230)')
            self.assertAlmostEqual(block_on_site.evaluate('(el) => el.getBoundingClientRect().top'), 24, delta=1)
            exported.set_viewport_size({'width': 1366, 'height': 900})
            expect(block_on_site).to_have_css('position', 'static')
            expect(block_on_site).to_have_css('background-image', 'none')
            expect(link).to_have_css('outline-color', 'rgb(188, 209, 35)')
            link.hover()
            expect(link).to_have_css('color', 'rgb(161, 178, 195)')
            browser.close()

    def test_container_grid_and_flex_profiles_render_after_reopen_and_export(self):
        from presets import block, project

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            outer, inner = 'a' * 32, 'b' * 32
            content = [block('text', name, name + ' paragraph') for name in ('One', 'Two', 'Three')]
            for item, path in zip(content, [[outer, inner], [outer, inner], [outer]]):
                item['containers'] = path
            saved = server.store.create(project('Layout test', '', '#112233', '#6644aa', content))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            choose = page.get_by_role('button', name='Layout test', exact=True)
            choose.click()
            expect(page.locator('#name')).to_have_text('Layout test')
            settings = page.get_by_role('button', name='Раскладка контейнера 1', exact=True)
            settings.click()
            modal = page.get_by_role('dialog', name='Раскладка · Контейнер 1')
            mobile = modal.locator('details').filter(has_text='Смартфон')
            desktop = modal.locator('details').filter(has_text='Десктоп')
            mobile.get_by_label('Раскладка', exact=True).select_option('flex')
            mobile.get_by_label('Направление Flexbox').select_option('column')
            mobile.get_by_label('Расстояние между элементами, px').fill('8')
            desktop.locator('summary').click()
            desktop.get_by_label('Раскладка', exact=True).select_option('grid')
            desktop.get_by_label('Колонки').fill('9')
            apply = modal.get_by_role('button', name='Применить раскладку')
            apply.click()
            expect(modal).to_be_visible()
            desktop.get_by_label('Колонки').fill('2')
            desktop.get_by_label('Расстояние между элементами, px').fill('20')
            desktop.get_by_label('Выравнивание элементов').select_option('start')
            apply.click()
            frame = page.frame_locator('#preview')
            container = frame.locator(f'[data-container="{outer}"]')
            expect(container).to_have_css('display', 'grid')
            expect(container).to_have_css('gap', '20px')
            expect(container).to_have_css('align-items', 'start')
            expect(container.locator(f'[data-container="{inner}"]')).to_have_css('display', 'block')
            page.get_by_role('button', name='Отменить правку').click()
            expect(container).to_have_css('display', 'block')
            page.get_by_role('button', name='Повторить правку').click()
            expect(container).to_have_css('display', 'grid')
            page.get_by_role('button', name='Смартфон', exact=True).click()
            expect(container).to_have_css('display', 'flex')
            expect(container).to_have_css('flex-direction', 'column')
            expect(container).to_have_css('gap', '8px')
            self.assertTrue(container.evaluate('(el) => document.documentElement.scrollWidth <= innerWidth'))
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            page.reload()
            choose.click()
            expect(container).to_have_css('display', 'grid')
            settings.click()
            modal.locator('details').filter(has_text='Десктоп').locator('summary').click()
            expect(desktop.get_by_label('Раскладка', exact=True)).to_have_value('grid')
            expect(desktop.get_by_label('Колонки')).to_have_value('2')
            modal.get_by_role('button', name='Закрыть').click()

            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            published = open_exported_page(browser, download.value.path(), 1366)
            released = published.locator(f'[data-container="{outer}"]')
            expect(released).to_have_css('display', 'grid')
            published.set_viewport_size({'width': 390, 'height': 900})
            expect(released).to_have_css('display', 'flex')
            expect(released).to_have_css('gap', '8px')

            page.get_by_role('button', name='Разгруппировать контейнер 1', exact=True).click()
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            self.assertNotIn('container_layout', server.store.get(saved['id']))
            page.get_by_role('button', name='Отменить правку').click()
            expect(container).to_have_css('display', 'grid')
            browser.close()

    def test_nested_containers_preserve_the_editor_and_responsive_export(self):
        from presets import block, project

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            first = block('text', 'First block', 'First paragraph')
            second = block('text', 'Second block', 'Second paragraph')
            second['layout'] = {'mobile': {'order': 1}}
            note = block('text', 'Note block')
            outside = block('text', 'Outside block')
            saved = server.store.create(project('Structure test', '', '#112233', '#6644aa',
                                                [block('hero', 'Structure'), first, second, note, outside]))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Structure test', exact=True).click()
            expect(page.locator('#name')).to_have_text('Structure test')
            page.get_by_role('button', name='Сгруппировать', exact=True).click()
            modal = page.get_by_role('dialog', name='Группировка блоков')
            create = modal.get_by_role('button', name='Создать контейнер')
            expect(modal.get_by_role('checkbox', name='Баннер')).to_be_disabled()
            modal.get_by_role('checkbox', name='Текст · First block').check()
            modal.get_by_role('checkbox', name='Текст · Note block').check()
            expect(create).to_be_disabled()
            modal.get_by_role('checkbox', name='Текст · Second block').check()
            create.click()
            page.get_by_role('button', name='Вложить блоки в контейнер 1').click()
            modal.get_by_role('checkbox', name='Текст · First block').check()
            modal.get_by_role('checkbox', name='Текст · Second block').check()
            create.click()

            structure = page.locator('#blocks')
            nested = structure.locator('.container-tree .container-tree')
            expect(nested.get_by_role('button', name='Текст · First block')).to_be_visible()
            outside_button = structure.get_by_role('button', name='Текст · Outside block')
            outside_button.drag_to(nested.get_by_role('button', name='Текст · Second block'))
            expect(nested.get_by_role('button', name='Текст · Outside block')).to_be_visible()
            page.get_by_role('button', name='Вынести из контейнера').click()
            expect(nested.get_by_role('button', name='Текст · Outside block')).to_have_count(0)
            page.get_by_role('button', name='Отменить правку').click()
            expect(nested.get_by_role('button', name='Текст · Outside block')).to_be_visible()
            page.get_by_role('button', name='Отменить правку').click()
            expect(nested.get_by_role('button', name='Текст · Outside block')).to_have_count(0)
            page.get_by_role('button', name='Опустить контейнер 1').click()
            expect(structure.locator(':scope > li').nth(1)).to_contain_text('Outside block')
            page.get_by_role('button', name='Отменить правку').click()

            page.get_by_role('button', name='Смартфон', exact=True).click()
            preview = page.frame_locator('#preview')
            inner = preview.locator('[data-container] [data-container]')
            expect(inner.locator('h2')).to_have_text(['Second block', 'First block'])
            page.get_by_role('button', name='Править в предпросмотре').click()
            expect(preview.locator('.preview-selected')).to_have_count(1)
            second_title = inner.get_by_role('heading', name='Second block')
            second_title.press('Enter')
            text = preview.get_by_label('Заголовок в предпросмотре')
            text.fill('Second updated')
            text.press('Enter')
            expect(page.get_by_label('Заголовок блока')).to_have_value('Second updated')
            expect(preview.locator('.preview-selected h2')).to_have_text('Second updated')
            page.get_by_role('button', name='Адаптивность', exact=True).click()
            page.get_by_label('Максимальная ширина блока, px').fill('280')
            page.get_by_label('Минимальная высота блока, px').fill('160')
            page.get_by_label('Внешний вертикальный отступ, px').fill('12')
            page.get_by_label('Горизонтальный внутренний отступ, px').fill('18')
            page.get_by_label('Радиус углов, px').fill('10')
            page.get_by_label('Размер текста, px').fill('20')
            page.get_by_label('Межстрочный интервал, %').fill('150')
            page.get_by_text('Оформление блока', exact=True).click()
            page.get_by_label('Семейство шрифтов').select_option('serif')
            page.get_by_label('Насыщенность шрифта').select_option('600')
            page.get_by_label('Межбуквенный интервал, px').fill('1')
            page.get_by_label('Цвет текста', exact=True).fill('#ffffff')
            page.get_by_label('Цвет фона блока', exact=True).fill('#243145')
            page.get_by_label('Толщина границы, px').fill('2')
            page.get_by_label('Цвет границы', exact=True).fill('#65a4bd')
            page.get_by_label('Тень блока').select_option('soft')
            page.get_by_label('Непрозрачность блока, %').fill('90')
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            edited = preview.locator(f'[data-block="{second["id"]}"]')
            expect(edited).to_have_css('max-width', '280px')
            expect(edited).to_have_css('min-height', '160px')
            expect(edited).to_have_css('margin-top', '12px')
            expect(edited).to_have_css('padding-left', '18px')
            expect(edited).to_have_css('border-radius', '10px')
            paragraph = edited.locator('p')
            expect(paragraph).to_have_css('line-height', '30px')
            expect(paragraph).to_have_css('font-family', 'Georgia, serif')
            expect(paragraph).to_have_css('font-weight', '600')
            expect(paragraph).to_have_css('letter-spacing', '1px')
            expect(paragraph).to_have_css('color', 'rgb(255, 255, 255)')
            expect(edited).to_have_css('background-color', 'rgb(36, 49, 69)')
            expect(edited).to_have_css('border-top', '2px solid rgb(101, 164, 189)')
            expect(edited).to_have_css('opacity', '0.9')
            expect(edited).not_to_have_css('box-shadow', 'none')
            page.get_by_role('button', name='Десктоп', exact=True).click()
            expect(edited).to_have_css('max-width', 'none')
            expect(edited).to_have_css('opacity', '1')
            page.reload()
            page.get_by_role('button', name='Structure test', exact=True).click()
            expect(nested.get_by_role('button', name='Текст · Second updated')).to_be_visible()
            expect(inner.locator('h2')).to_have_text(['First block', 'Second updated'])

            project_blocks = server.store.get(saved['id'])['blocks']
            outer, inside = project_blocks[1]['containers']
            self.assertEqual(project_blocks[3]['containers'], [outer])
            self.assertNotIn('containers', project_blocks[4])
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(download.value.path()) as archive:
                markup = archive.read('index.html').decode()
                self.assertIn(f'<div data-container="{outer}"><div data-container="{inside}">', markup)
                self.assertIn('max-width:280px;min-height:160px;margin-block:12px;padding-inline:18px;border-radius:10px;', markup)
                self.assertIn('line-height:150%', markup)
                self.assertIn('font-family:Georgia,serif;color:#ffffff;background-color:#243145;', markup)
                self.assertIn('border:2px solid #65a4bd;box-shadow:0 4px 16px #0004;opacity:90%', markup)
                self.assertIn('site-order.js', archive.namelist())
            page.get_by_role('button', name='Разгруппировать контейнер 1', exact=True).click()
            expect(structure.locator('.container-tree')).to_have_count(1)
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            self.assertEqual(server.store.get(saved['id'])['blocks'][1]['containers'], [inside])
            browser.close()

    def test_edit_preview_selects_and_saves_plain_text_in_zip(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            origin = f'http://127.0.0.1:{server.server_port}'
            page.goto(origin)
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_role('button', name='Смартфон', exact=True).click()
            frame = page.frame_locator('#preview')
            mode = page.get_by_role('button', name='Править в предпросмотре')
            expect(frame.locator('[data-preview-field]')).to_have_count(0)
            mode.click()
            expect(frame.locator('.hero')).to_have_class('hero preview-selected')
            expect(frame.locator('.hero')).to_have_css('outline-color', 'rgb(80, 168, 255)')
            frame.locator('.faq summary').first.click()
            expect(frame.locator('.faq')).to_have_class('faq wrap preview-selected')
            expect(page.locator('#blocks [aria-current="true"]')).to_contain_text('FAQ')
            faq_title = frame.locator('.faq h2')
            faq_title.press('Enter')
            editor = frame.get_by_label('Заголовок в предпросмотре')
            editor.fill('Вопросы <script>demo</script>')
            editor.press('Enter')
            expect(page.get_by_label('Заголовок блока')).to_have_value('Вопросы <script>demo</script>')
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            expect(faq_title).to_have_text('Вопросы <script>demo</script>')
            frame.locator('.hero p').click()
            paragraph = frame.get_by_label('Абзац в предпросмотре')
            paragraph.fill('Первая строка\nВторая строка')
            frame.get_by_role('button', name='Применить', exact=True).click()
            expect(page.get_by_label('Текст', exact=True)).to_have_value('Первая строка\nВторая строка')
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            page.get_by_role('button', name='Отменить правку').click()
            expect(frame.locator('.hero p')).not_to_have_text('Первая строка Вторая строка')
            page.get_by_role('button', name='Повторить правку').click()
            expect(frame.locator('.hero p')).to_have_text('Первая строка Вторая строка')
            mode.click()
            expect(frame.locator('[data-preview-field]')).to_have_count(0)
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(download.value.path()) as site:
                html = site.read('index.html').decode()
                self.assertIn('Вопросы &lt;script&gt;demo&lt;/script&gt;', html)
                self.assertIn('Первая строка\nВторая строка', html)
                self.assertNotIn('data-preview-field', html)
                self.assertNotIn('preview-edit', html)
            page.get_by_label('Название проекта').fill('Aviamasters — обзор')
            page.get_by_role('button', name='Сохранить', exact=True).click()
            expect(page.locator('#name')).to_have_text('Aviamasters — обзор')
            page.reload()
            expect(page.locator('#name')).to_have_text('Aviamasters — обзор')
            expect(page.locator('#projects [aria-current="true"]')).to_have_text('Aviamasters — обзор')
            expect(frame.locator('.hero p')).to_have_text('Первая строка Вторая строка')
            browser.close()

    def test_edit_preview_cancels_drafts_and_respects_sidebar_changes(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Править в предпросмотре').click()
            frame = page.frame_locator('#preview')
            heading = frame.locator('h1')
            heading.click()
            editor = frame.get_by_label('Заголовок в предпросмотре')
            editor.fill('Отменённый заголовок')
            editor.press('Escape')
            expect(heading).to_have_text('Aviamasters')
            expect(page.get_by_role('button', name='Отменить правку')).to_be_disabled()

            heading.click()
            editor.fill('Устаревший черновик')
            page.get_by_label('Заголовок блока').fill('Сохранено из панели')
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            expect(editor).to_have_value('Устаревший черновик')
            editor.press('Enter')
            expect(page.locator('#status')).to_contain_text('Поле изменилось в панели настроек')
            expect(heading).to_have_text('Сохранено из панели')
            expect(page.get_by_label('Заголовок блока')).to_have_value('Сохранено из панели')
            browser.close()

    def test_editor_and_mobile_export(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            origin = f'http://127.0.0.1:{server.server_port}'
            page.goto(origin, wait_until='networkidle')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            expect(page.locator('#templates option')).to_have_count(11)
            page.get_by_role('button', name='Дублировать', exact=True).click()
            expect(page.locator('#name')).to_have_text('Aviamasters — копия')
            page.get_by_label('Заголовок блока').fill('Мой новый обзор')
            expect(page.frame_locator('#preview').locator('h1')).to_have_text('Мой новый обзор')
            page.get_by_role('button', name='Смартфон', exact=True).click()
            self.assertEqual(page.locator('#preview').evaluate('(el) => el.offsetWidth'), 390)
            frame = page.locator('#preview')
            rotate = page.get_by_role('button', name='Повернуть экран')
            rotate.click()
            expect(rotate).to_have_attribute('aria-pressed', 'true')
            self.assertEqual(frame.evaluate('(el) => [el.offsetWidth, el.offsetHeight]'), [844, 390])
            rotate.click()
            self.assertEqual(frame.evaluate('(el) => [el.offsetWidth, el.offsetHeight]'), [390, 844])
            page.get_by_role('button', name='Адаптивность', exact=True).click()
            page.get_by_label('Размер заголовков, px').fill('32')
            page.get_by_label('Фокус кадрирования').select_option('top')
            sample = Path(__file__).resolve().parents[1] / 'web/assets/pickaxe.webp'
            with page.expect_response(lambda response: response.url.endswith('/api/media')) as upload:
                page.get_by_label('Изображение для устройства').set_input_files(sample)
            self.assertTrue(upload.value.ok)
            filename = sha256(sample.read_bytes()).hexdigest() + '.webp'
            photo = page.frame_locator('#preview').locator('.hero img')
            expect(photo).to_have_css('object-position', '50% 0%')
            expect(photo).to_have_js_property('currentSrc', f'{origin}/assets/{filename}')
            expect(page.frame_locator('#preview').locator('h1')).to_have_css('font-size', '32px')
            page.get_by_label('Скрыть блок').check()
            expect(page.frame_locator('#preview').locator('h1')).to_be_hidden()
            page.get_by_role('button', name='Десктоп', exact=True).click()
            expect(page.frame_locator('#preview').locator('h1')).to_be_visible()
            expect(photo).to_have_js_property('currentSrc', f'{origin}/assets/avia.webp')
            expect(page.frame_locator('#preview').locator('h1')).not_to_have_css('font-size', '32px')

            page.get_by_role('button', name='Смартфон', exact=True).click()
            page.get_by_label('Скрыть блок').uncheck()
            expect(page.frame_locator('#preview').locator('h1')).to_be_visible()
            page.get_by_label('Ширина предпросмотра').select_option('custom')
            page.get_by_label('Пользовательская ширина, px').fill('333')
            self.assertEqual(page.locator('#preview').evaluate('(el) => el.offsetWidth'), 333)
            page.get_by_role('button', name='Дизайн', exact=True).click()
            page.get_by_label('Анимация баннера').uncheck()
            expect(page.frame_locator('#preview').locator('body')).not_to_have_class('site motion')
            page.get_by_role('button', name='SEO', exact=True).click()
            page.get_by_label('Публичный адрес').fill('https://example.org')
            page.get_by_role('button', name='Сохранить', exact=True).click()
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            page.get_by_role('button', name='Вес на смартфоне').click()
            weights = page.get_by_role('dialog', name='Вес страницы на смартфоне')
            expect(weights).to_contain_text('Начальные ресурсы')
            expect(weights).to_contain_text('site.css')
            weights.get_by_role('button', name='Закрыть').click()
            page.get_by_role('button', name='Проверить', exact=True).click()
            expect(page.get_by_role('dialog')).to_contain_text('✓ Canonical и sitemap')
            page.get_by_role('button', name='Закрыть').click()
            with page.expect_download() as info:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(info.value.path()) as site:
                self.assertIn('sitemap.xml', site.namelist())
                self.assertIn('Мой новый обзор', site.read('index.html').decode())
            with page.expect_download() as info:
                page.get_by_role('button', name='Резервная копия', exact=True).click()
            page.locator('#backup-file').set_input_files({'name':'test.zip','mimeType':'application/zip',
                                                          'buffer':Path(info.value.path()).read_bytes()})
            expect(page.locator('#name')).to_have_text('Aviamasters — копия — восстановлен')
            expect(page.frame_locator('#preview').locator('h1')).to_have_text('Мой новый обзор')
            page.get_by_role('button', name='Новая страница').click()
            page.get_by_label('Название в меню').fill('My Guide')
            page.get_by_label('Адрес без .html').fill('guide')
            page.get_by_role('button', name='Создать', exact=True).click()
            expect(page.frame_locator('#preview').locator('h1')).to_have_text('My Guide')
            page.get_by_label('Страница', exact=True).select_option('')
            expect(page.frame_locator('#preview').locator('h1')).to_have_text('Мой новый обзор')
            page.get_by_role('button', name='Языковая версия', exact=True).click()
            page.get_by_label('Название в меню').fill('Português')
            page.get_by_label('Адрес без .html').fill('pt')
            page.get_by_role('dialog').get_by_label('Код языка').fill('pt-BR')
            page.get_by_role('button', name='Создать языковую версию').click()
            expect(page.frame_locator('#preview').locator('html')).to_have_attribute('lang', 'pt-BR')
            expect(page.frame_locator('#preview').locator('.language-links')).to_contain_text('pt-BR')
            page.get_by_role('button', name='Медиатека', exact=True).click()
            expect(page.locator('.media-card')).to_have_count(4)
            page.get_by_role('button', name='Закрыть').click()
            projects = page.request.get(origin + '/api/library').json()['projects']
            for name in ('Crash Miner', 'Aviamasters', 'Falling Pickaxe'):
                project = next(p for p in projects if p['name'] == name)
                landing = browser.new_page()
                landing.goto(origin + '/preview/' + project['id'])
                expect(landing.locator('h1')).to_have_text(name)
                self.assertGreater(landing.locator('.hero img').evaluate('(el) => el.naturalWidth'), 0)
                for width in (320, 360, 375, 390, 414, 430, 768, 1366):
                    landing.set_viewport_size({'width': width, 'height': 820})
                    self.assertLessEqual(landing.evaluate('document.documentElement.scrollWidth'), width, (name, width))
                landing.locator('summary').first.click()
                self.assertTrue(landing.locator('details').first.evaluate('el => el.open'))
                landing.close()
            page.get_by_label('Тип блока').select_option('rich_text')
            page.locator('#add').click()
            rich = page.get_by_label('Текст', exact=True)
            rich.fill('Формат')
            rich.select_text()
            page.get_by_role('button', name='Полужирный').click()
            expect(page.frame_locator('#preview').locator('.rich_text strong')).to_have_text('Формат')
            page.get_by_label('Тип блока').select_option('custom_html')
            page.locator('#add').click()
            page.get_by_label('HTML-фрагмент', exact=True).fill('<p><strong>Фрагмент</strong></p>')
            fragment = page.frame_locator('#preview').frame_locator('.custom_html iframe')
            expect(fragment.locator('strong')).to_have_text('Фрагмент')
            page.get_by_role('button', name='Дублировать блок').click()
            expect(page.frame_locator('#preview').locator('.custom_html iframe')).to_have_count(2)
            page.get_by_label('HTML-фрагмент', exact=True).fill('<p>Копия</p>')
            expect(page.frame_locator('#preview').frame_locator('.custom_html iframe').last.locator('p')).to_have_text('Копия')
            expect(page.frame_locator('#preview').frame_locator('.custom_html iframe').first.locator('strong')).to_have_text('Фрагмент')
            page.get_by_label('Тип блока').select_option('tabs')
            page.locator('#add').click()
            page.get_by_label('Текст', exact=True).fill('Один|Первый текст\nДва|Второй текст')
            expect(page.frame_locator('#preview').locator('.tabs')).to_contain_text('Второй текст')
            page.frame_locator('#preview').get_by_text('Два', exact=True).click()
            expect(page.frame_locator('#preview').get_by_text('Второй текст', exact=True)).to_be_visible()
            page.get_by_label('Тип блока').select_option('gallery')
            page.locator('#add').click()
            page.get_by_label('Загрузить медиа').set_input_files(Path(__file__).resolve().parents[1] / 'web/assets/crash.webp')
            gallery = page.frame_locator('#preview').locator('.gallery')
            gallery_image = gallery.locator('img')
            expect(gallery_image).to_have_attribute('src', re.compile('/assets/.+\\.webp'))
            gallery.evaluate('section => section.scrollIntoView({block: "center", behavior: "instant"})')
            expect(gallery_image).to_be_visible()
            page.reload(wait_until='networkidle')
            page.get_by_role('button', name='Aviamasters — копия — восстановлен', exact=True).click()
            page.get_by_label('Страница', exact=True).select_option('pt')
            expect(gallery_image).to_have_attribute('src', re.compile('/assets/.+\\.webp'))
            gallery.evaluate('section => section.scrollIntoView({block: "center", behavior: "instant"})')
            expect(gallery_image).to_be_visible()
            page.get_by_label('Тип блока').select_option('mobile_cta')
            page.locator('#add').click()
            expect(page.locator('#blocks button[aria-current=true]')).to_contain_text('Закреплённая мобильная кнопка')
            page.get_by_label('Текст кнопки').fill('Длинный текст для закреплённой мобильной панели ' * 2)
            page.get_by_label('Ссылка кнопки').fill('https://example.org/')
            page.get_by_role('button', name='Смартфон', exact=True).click()
            page.get_by_role('button', name='Адаптивность', exact=True).click()
            page.get_by_label('Показывать кнопку до ширины, px').fill('390')
            page.get_by_role('button', name='Сохранить', exact=True).click()
            preview = page.frame_locator('#preview')
            frame = page.locator('#preview').element_handle().content_frame()
            padding, height = frame.wait_for_function('''() => {
                const styles = [...document.querySelectorAll('head style')].map(node => node.textContent).join('');
                const height = document.querySelector('.mobile_cta')?.offsetHeight;
                return height && styles.includes('min-width: 391px')
                    ? [parseFloat(getComputedStyle(document.body).paddingBottom), height] : false;
            }''').json_value()
            self.assertGreaterEqual(padding, height)
            action_bar = preview.locator('.mobile_cta')
            body = preview.locator('body')
            page.get_by_label('Ширина предпросмотра').select_option('414')
            expect(action_bar).to_be_hidden()
            expect(body).to_have_css('padding-bottom', '0px')
            page.get_by_role('button', name='Каталог игр', exact=True).click()
            game_dialog = page.get_by_role('dialog')
            game_dialog.get_by_role('button', name='Новая карточка').click()
            game_dialog.get_by_label('Название', exact=True).fill('Test Game')
            game_dialog.get_by_label('Разработчик', exact=True).fill('Test Studio')
            game_dialog.get_by_role('button', name='Сохранить карточку').click()
            expect(game_dialog.get_by_role('button', name='Создать проект по карточке')).to_be_enabled()
            game_dialog.get_by_role('button', name='Создать проект по карточке').click()
            expect(page.frame_locator('#preview').locator('h1')).to_have_text('Test Game')
            page.get_by_role('button', name='Импорт HTML').click()
            page.get_by_label('Локальный HTML-файл').set_input_files({
                'name': 'local.html', 'mimeType': 'text/html',
                'buffer': (b'<meta name="robots" content="noindex"><meta property="og:title" content="Social title">'
                           b'<meta property="og:locale" content="ar_EG"><h1>Local import</h1><nav><a href="#target">Jump to section</a></nav>'
                           b'<section id="target"><p>Offline content.</p></section>'
                           b'<a class="btn" href="#target">Read more</a>'),
            })
            page.get_by_role('button', name='Импортировать файл').click()
            result = page.get_by_role('dialog', name='Результат импорта')
            expect(result).to_contain_text('Блоков: 5 · Ссылок: 2 · Изображений: 0')
            expect(result).to_contain_text('Источник содержит запрет индексации')
            result.get_by_role('button', name='Закрыть').click()
            expect(page.locator('#name')).to_have_text('Local import')
            expect(page.frame_locator('#preview').get_by_text('Offline content.')).to_be_visible()
            imported = page.frame_locator('#preview')
            expect(imported.locator('html')).to_have_attribute('lang', 'ar-EG')
            expect(imported.locator('html')).to_have_attribute('dir', 'rtl')
            jump = imported.get_by_role('link', name='Jump to section')
            target = imported.get_by_text('Offline content.', exact=True)
            expect(imported.locator('.button .cta')).to_have_text('Read more')
            expect(jump).to_have_attribute('href', '#' + target.get_attribute('id'))
            jump.click()
            self.assertEqual(target.evaluate('(el) => el.ownerDocument.defaultView.location.hash'),
                             '#' + target.get_attribute('id'))
            page.get_by_role('button', name='SEO', exact=True).click()
            expect(page.get_by_label('Заголовок карточки')).to_have_value('Social title')

            self.assertEqual(errors, [])
            browser.close()

    def test_import_edit_compare_and_export(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 950}, accept_downloads=True)
            origin = f'http://127.0.0.1:{server.server_port}'
            page.goto(origin)
            page.get_by_role('button', name='Импорт HTML').click()
            page.get_by_label('Локальный HTML-файл').set_input_files({
                'name': 'local.html', 'mimeType': 'text/html',
                'buffer': b'<html lang="en"><h1>Original title</h1><p>Article text.</p></html>',
            })
            page.get_by_role('button', name='Импортировать файл').click()
            imported = page.get_by_role('dialog', name='Результат импорта')
            imported.get_by_role('button', name='Сохранить импорт как шаблон').click()
            expect(imported.get_by_role('status')).to_contain_text('Шаблон сохранён')
            imported.get_by_role('button', name='Закрыть').click()
            project_frame = page.frame_locator('#preview')
            expect(project_frame.locator('h1')).to_have_text('Original title')
            page.get_by_label('Заголовок блока').fill('Edited title')
            expect(project_frame.locator('h1')).to_have_text('Edited title')
            page.get_by_role('button', name='Смартфон', exact=True).click()
            page.get_by_role('button', name='История', exact=True).click()
            page.get_by_role('button', name='Сравнить версию 1', exact=True).click()
            comparison = page.get_by_role('dialog', name='Сравнение версий проекта')
            previous = comparison.frame_locator('iframe[title="Версия 1"]')
            current = comparison.frame_locator('iframe[title="Текущая версия 2"]')
            expect(previous.locator('h1')).to_have_text('Original title')
            expect(current.locator('h1')).to_have_text('Edited title')
            self.assertEqual(previous.locator('html').evaluate('(el) => el.ownerDocument.defaultView.innerWidth'), 390)
            comparison.get_by_label('Профиль', exact=True).select_option('768')
            self.assertEqual(current.locator('html').evaluate('(el) => el.ownerDocument.defaultView.innerWidth'), 768)
            comparison.get_by_role('button', name='Закрыть сравнение').click()
            page.get_by_role('button', name='Мобильные проверки').click()
            expect(page.get_by_role('dialog')).to_contain_text('Один видимый непустой H1 на смартфоне')
            page.get_by_role('button', name='Закрыть', exact=True).click()
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(download.value.path()) as archive:
                self.assertIn('<h1>Edited title</h1>', archive.read('index.html').decode())
            browser.close()

    def test_url_import_preserves_mobile_images_and_editable_inline_appearance(self):
        from io import BytesIO
        from PIL import Image

        html = b'''<html lang="en"><head><meta property="og:image" content="/social.webp"></head>
        <body style="background-color:#eef; color:#17223c">
        <h1 style="font-size:38px">Reference article</h1>
        <picture>
          <source media="(max-width: 599px)" type="image/avif" srcset="/phone.avif">
          <source media="(min-width: 600px) and (max-width: 1023px)" srcset="/tablet.webp">
          <img src="/desktop.webp" alt="Article cover">
        </picture>
        <section style="background:linear-gradient(90deg,#def,#edf); padding:24px; border-radius:12px">
          <h2 style="font-size:28px">Details</h2><p style="font-size:18px">Readable info.</p>
        </section><section style="display:grid;grid-template-columns:1fr 1fr;gap:18px">
          <article><h2>One card</h2><p>Alpha</p></article><article><h2>Another card</h2><p>Beta</p></article>
        </section></body></html>'''
        fixtures = Path(__file__).resolve().parents[1] / 'web/assets'
        phone = BytesIO()
        Image.new('RGB', (160, 120), '#3274ab').save(phone, 'AVIF')
        samples = {key: (fixtures / name).read_bytes() for key, name in {
            'tablet.webp': 'crash.webp', 'desktop.webp': 'pickaxe.webp', 'social.webp': 'avia.webp'}.items()}
        samples['phone.avif'] = phone.getvalue()
        filenames = {key: sha256(payload).hexdigest() + '.' + key.rsplit('.', 1)[-1] for key, payload in samples.items()}

        def fetch(url, types, _limit, **_kwargs):
            if url == 'https://example.org/reference' and 'text/html' in types:
                return html, url, 'utf-8'
            return samples[url.rsplit('/', 1)[-1]], url, 'utf-8'

        with (TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools,
              patch('importer.fetch_resource', side_effect=fetch) as requests):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 950}, accept_downloads=True)
            origin = f'http://127.0.0.1:{server.server_port}'
            page.goto(origin, wait_until='networkidle')
            page.get_by_role('button', name='Импорт HTML').click()
            page.get_by_label('Адрес публичной страницы').fill('https://example.org/reference')
            page.get_by_label('Изображения с разрешением на использование').select_option('hero')
            page.get_by_role('button', name='Импортировать URL').click()
            report = page.get_by_role('dialog', name='Результат импорта')
            expect(report).to_contain_text('Адаптивных версий изображения: 2')
            expect(report).to_contain_text('Блоков с перенесённым оформлением: 2')
            expect(report).to_contain_text('Контейнеров с раскладкой: 1')
            report.get_by_role('button', name='Закрыть', exact=True).click()
            preview = page.frame_locator('#preview')
            expect(preview.locator('h1')).to_have_css('font-size', '38px')
            expect(preview.locator('h2', has_text='Details')).to_have_css('font-size', '28px')
            expect(preview.get_by_text('Readable info.')).to_have_css('font-size', '18px')
            expect(preview.locator('.text', has_text='Readable info.')).to_have_css('border-radius', '12px')
            page.get_by_label('Заголовок блока').fill('Edited reference')
            expect(preview.locator('h1')).to_have_text('Edited reference')
            page.get_by_role('button', name='Смартфон', exact=True).click()
            page.get_by_role('button', name='Адаптивность', exact=True).click()
            for device, ratio in (('mobile', 'square'), ('tablet', 'portrait'), ('desktop', 'landscape')):
                page.get_by_label('Устройство', exact=True).select_option(device)
                page.get_by_label('Пропорции кадра').select_option(ratio)
            expect(preview.get_by_alt_text('Article cover')).to_have_css('aspect-ratio', '16 / 9')
            page.reload(wait_until='networkidle')
            page.get_by_role('button', name='Reference article', exact=True).click()
            expect(preview.locator('h1')).to_have_text('Edited reference')
            saved = next(item for item in server.store.list() if item['name'] == 'Reference article')
            self.assertEqual(server.store.get(saved['id'])['social_image'], filenames['social.webp'])
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(download.value.path()) as archive:
                for filename in filenames.values():
                    self.assertIn('assets/' + filename, archive.namelist())
            for width, variant, ratio in ((390, 'phone.avif', '1 / 1'), (768, 'tablet.webp', '4 / 5'),
                                          (1366, 'desktop.webp', '16 / 9')):
                exported = open_exported_page(browser, download.value.path(), width)
                cover = exported.get_by_alt_text('Article cover')
                expect(cover).to_have_js_property('currentSrc', 'https://export.example/assets/' + filenames[variant])
                expect(cover).to_have_css('aspect-ratio', ratio)
                expect(cover).to_have_css('object-fit', 'cover')
                dimensions = cover.bounding_box()
                horizontal, vertical = map(int, ratio.split(' / '))
                self.assertAlmostEqual(dimensions['width'] / dimensions['height'], horizontal / vertical, places=2)
                expect(exported.get_by_role('heading', level=1)).to_have_text('Edited reference')
                grid = exported.locator('[data-container]')
                expect(grid).to_have_css('gap', '18px')
                self.assertEqual(grid.evaluate('(node) => getComputedStyle(node).gridTemplateColumns.split(" ").length'),
                                 1 if width < 600 else 2)
                exported.close()
            self.assertEqual(requests.call_count, 5)
            browser.close()

    def test_browser_import_measures_class_styles_and_compares_without_source_scripts(self):
        html = b'''<html lang="en"><head><link rel="stylesheet" href="/theme.css">
          <link rel="stylesheet" href="https://other.example/tracker.css"></head>
          <body class="reference"><h1 class="lead">Measured article</h1>
          <picture><source media="(max-width: 599px)" srcset="/phone.webp">
          <img src="/approved.webp" alt="Approved cover"></picture>
          <div class="cards"><article><h2>One</h2><p class="copy">First card</p></article>
          <article><h2>Two</h2><p class="copy">Second card</p></article></div>
          <img src="https://other.example/pixel.png" alt="Unavailable in capture">
          <script>document.querySelector("h1").textContent = "Unexpected script";</script>
          <iframe src="https://other.example/external"></iframe></body></html>'''
        stylesheet = b'''
          @import url("https://other.example/reachable.css");
          .reference { background: #eef; color: #202e46; font-family: sans-serif; }
          .lead { font-size: 48px; }
          .copy { font-size: 20px; }
          .cards { display: grid; grid-template-columns: repeat(2, 1fr); gap: 16px;
                   background-image: url("https://other.example/tracking.png"); }
          @media (max-width: 599px) {
            .lead { font-size: 24px; }
            .copy { font-size: 16px; }
            .cards { grid-template-columns: 1fr; }
          }
          @media (min-width: 600px) and (max-width: 1023px) {
            .lead { font-size: 36px; }
          }
        '''
        source_url = 'https://example.org/article'
        from base64 import b64encode

        assets = Path(__file__).resolve().parents[1] / 'web/assets'
        images = {'approved.webp': (assets / 'avia.webp').read_bytes(), 'phone.webp': (assets / 'crash.webp').read_bytes()}

        def fetch(url, types, _limit, **options):
            if url == source_url and 'text/html' in types:
                return html, url, 'utf-8'
            filename = url.rsplit('/', 1)[-1]
            if filename in images:
                self.assertIn('image/webp', types)
                return images[filename], url, 'utf-8'
            self.assertEqual(url, 'https://example.org/theme.css')
            self.assertEqual(types, {'text/css'})
            self.assertTrue(options['same_origin'])
            return stylesheet, url, 'utf-8'

        with (TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools,
              patch('importer.fetch_resource', side_effect=fetch) as network):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 950}, accept_downloads=True)
            origin = f'http://127.0.0.1:{server.server_port}'
            attempted = []
            page.on('request', lambda request: attempted.append(request.url))
            page.goto(origin, wait_until='networkidle')
            page.get_by_role('button', name='Импорт HTML').click()
            page.get_by_label('Адрес публичной страницы').fill(source_url)
            page.get_by_label('Изображения с разрешением на использование').select_option('hero')
            page.get_by_label('Измерить оформление в браузере').check()
            page.get_by_role('button', name='Импортировать URL').click()
            result = page.get_by_role('dialog', name='Результат импорта')
            expect(result).to_contain_text('Измерено размеров экрана: 3')
            expect(result).to_contain_text('Контейнеров с раскладкой: 1')
            expect(result).to_contain_text('Таблиц стилей пропущено или недоступно: 1.')
            result.get_by_role('button', name='Сравнить с исходным макетом').click()
            compare = page.get_by_role('dialog', name='Сравнение после импорта')
            original = compare.frame_locator('iframe[title="Исходный макет"]')
            imported = compare.frame_locator('iframe[title="Импортированный проект"]')
            expect(compare.get_by_text('Сопоставлено текстовых элементов: 5', exact=False)).to_be_visible()
            expect(compare.get_by_text('Выход за ширину экрана', exact=False)).to_be_visible()
            expect(original.get_by_alt_text('Approved cover')).to_have_attribute('src', re.compile(r'^data:image/webp;base64,'))
            self.assertGreater(original.get_by_alt_text('Approved cover').evaluate('(image) => image.naturalWidth'), 0)
            self.assertIsNone(original.get_by_alt_text('Unavailable in capture').get_attribute('src'))
            for size, value in (('1366', '48px'), ('768', '36px'), ('390', '24px')):
                compare.get_by_label('Профиль', exact=True).select_option(size)
                for frame in (original, imported):
                    expect(frame.get_by_role('heading', level=1)).to_have_text('Measured article')
                    expect(frame.get_by_role('heading', level=1)).to_have_css('font-size', value)
                    self.assertEqual(frame.locator('html').evaluate('(node) => node.ownerDocument.defaultView.innerWidth'), int(size))
                selected = images['phone.webp' if size == '390' else 'approved.webp']
                expect(original.get_by_alt_text('Approved cover')).to_have_js_property(
                    'currentSrc', 'data:image/webp;base64,' + b64encode(selected).decode('ascii'))
            self.assertFalse(any(address.startswith('https://') for address in attempted))
            self.assertEqual(network.call_count, 4)
            compare.get_by_role('button', name='Закрыть сравнение').click()
            saved = next(item for item in server.store.list() if item['name'] == 'Measured article')
            project = server.store.get(saved['id'])
            self.assertEqual(project['blocks'][1]['layout']['desktop']['heading_size'], 48)
            self.assertEqual(project['blocks'][1]['layout']['mobile']['heading_size'], 24)
            self.assertEqual(project['background'], '#eeeeff')
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            exported = open_exported_page(browser, download.value.path(), 390)
            expect(exported.get_by_role('heading', level=1)).to_have_css('font-size', '24px')
            expect(exported.locator('[data-container]')).to_have_css('gap', '16px')
            self.assertEqual(exported.locator('[data-container]').evaluate(
                '(node) => getComputedStyle(node).gridTemplateColumns.split(" ").length'), 1)
            browser.close()

    def test_imported_section_can_be_saved_reused_and_reopened_as_editable_blocks(self):
        html = b'''<style>
        #chosen { display:grid;grid-template-columns:1fr 1fr;gap:16px }
        #chosen > h2 { font-size:35px }
        @media (max-width:599px) { #chosen {grid-template-columns:1fr} }
        </style>
        <section><h2>Unselected content</h2><p>Outside.</p></section>
        <section id="chosen"><h2>Selected section</h2><p id="detail">Imported detail.</p>
          <article><h3>Internal card</h3><p>Card text.</p></article>
          <a class="button" href="#detail">Jump to imported detail</a>
        </section>'''
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 950}, accept_downloads=True)
            origin = f'http://127.0.0.1:{server.server_port}'
            page.goto(origin, wait_until='networkidle')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            original = next(item for item in server.store.list() if item['name'] == 'Aviamasters')
            block_count = len(server.store.get(original['id'])['blocks'])
            page.get_by_role('button', name='Импорт HTML').click()
            page.get_by_label('Что импортировать', exact=True).select_option('section')
            page.get_by_label('Локальный HTML-файл').set_input_files(
                {'name': 'sample.html', 'mimeType': 'text/html', 'buffer': html})
            page.get_by_role('button', name='Импортировать файл').click()
            modal = page.get_by_role('dialog', name='Импорт отдельной секции')
            source = modal.frame_locator('iframe[title="Выбор секции в исходном макете"]')
            source.get_by_role('heading', name='Selected section').click()
            expect(modal.get_by_label('Название импортируемого компонента')).to_have_value('Selected section')
            modal.get_by_role('button', name='Проверить состав секции').click()
            expect(modal.get_by_role('status')).to_contain_text('Блоков: 4 · Контейнеров: 1')
            expect(modal.locator('li').filter(has_text='Unselected content')).to_have_count(0)
            modal.get_by_label('Название импортируемого компонента').fill('Reusable imported section')
            modal.get_by_role('button', name='Сохранить в мои компоненты').click()
            expect(modal.get_by_role('status')).to_have_text('Компонент сохранён в библиотеке.')
            self.assertEqual(len(server.store.list()), 3)
            modal.get_by_role('button', name='Вставить в текущий проект').click()
            expect(modal).to_be_hidden()
            first = server.store.get(original['id'])
            self.assertEqual(len(first['blocks']), block_count + 4)
            preview = page.frame_locator('#preview')
            expect(preview.get_by_role('heading', name='Selected section')).to_have_css('font-size', '35px')
            expect(preview.get_by_role('heading', name='Unselected content')).to_have_count(0)
            page.reload(wait_until='networkidle')
            page.get_by_role('button', name='Мои компоненты', exact=True).click()
            library = page.get_by_role('dialog', name='Мои компоненты')
            library.get_by_label('Сохранённый компонент').select_option(label='Reusable imported section')
            library.get_by_role('button', name='Вставить компонент').click()
            expect(library).to_be_hidden()
            expect(preview.get_by_role('heading', name='Selected section')).to_have_count(2)
            rebuilt = server.store.get(original['id'])
            first_group, second_group = rebuilt['blocks'][-8:-4], rebuilt['blocks'][-4:]
            self.assertNotEqual(first_group[0]['containers'], second_group[0]['containers'])
            self.assertEqual(rebuilt['revision'], original['revision'] + 2)
            with page.expect_download() as downloaded:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(downloaded.value.path()) as export:
                markup = export.read('index.html').decode()
            for group in (first_group, second_group):
                destination = 'block-' + group[1]['id']
                self.assertIn(f'id="{destination}"', markup)
                self.assertIn(f'href="#{destination}">Jump to imported detail', markup)
                self.assertEqual(rebuilt['container_layout'][group[0]['containers'][0]]['mobile']['columns'], 1)
            browser.close()

    def test_import_queue_finishes_while_dialog_is_closed_and_persists_measured_styles(self):
        source = b'''<!doctype html><style>h1{font-size:36px}
          @media(max-width:599px){h1{font-size:23px}}</style><main id="project"></main>
          <script>document.querySelector('#project').innerHTML = '<h1>Queued workshop</h1><p>Editable text</p>';</script>'''
        with TemporaryDirectory() as directory, sync_playwright() as tools:
            launcher = os.environ.get('STUDIO_CHROMIUM')
            worker = os.environ.get('STUDIO_CAPTURE_CHROMIUM') or launcher or tools.chromium.executable_path
            browser = tools.chromium.launch(executable_path=launcher)
            page = browser.new_page(viewport={'width': 1440, 'height': 950}, accept_downloads=True)
            with patch.dict(os.environ, STUDIO_CAPTURE_CHROMIUM=worker), browser_server(directory) as server:
                page.goto(f'http://127.0.0.1:{server.server_port}')
                opener = page.get_by_role('button', name='Очередь импорта', exact=True)
                opener.click()
                queue = page.get_by_role('dialog', name='Очередь импорта')
                queue.get_by_label('Локальный HTML-файл').set_input_files({
                    'name': 'workshop.html', 'mimeType': 'text/html', 'buffer': source})
                queue.get_by_label('Выполнить скрипты в изолированном браузере').check()
                queue.get_by_role('button', name='Добавить HTML-файл').click()
                expect(queue.get_by_role('status')).to_have_text('HTML-файл добавлен в очередь.')
                queue.get_by_role('button', name='Закрыть').click()
                page.reload()
                begin = page.evaluate("""async () => (await (await fetch('/api/import-queue')).json())[0].id""")
                job = page.evaluate("""async id => {
                    for (let attempt = 0; attempt < 40; attempt++) {
                        const job = (await (await fetch('/api/import-queue')).json()).find(item => item.id === id);
                        if (['failed', 'completed'].includes(job.state)) return job;
                        await new Promise(resolve => setTimeout(resolve, 350));
                    }
                }""", begin)
                self.assertIsNotNone(job)
                self.assertEqual(job['state'], 'completed', job['message'])
            with browser_server(directory) as server:
                page.goto(f'http://127.0.0.1:{server.server_port}')
                page.get_by_role('button', name='Очередь импорта', exact=True).click()
                queue.get_by_role('button', name='Открыть проект').click()
                preview = page.frame_locator('#preview')
                expect(preview.get_by_role('heading', name='Queued workshop')).to_have_css('font-size', '36px')
                expect(preview.get_by_text('Editable text')).to_be_visible()
                with page.expect_download() as downloaded:
                    page.get_by_role('button', name='Экспорт ZIP').click()
                exported = open_exported_page(browser, downloaded.value.path(), 390)
                expect(exported.get_by_role('heading', name='Queued workshop')).to_have_css('font-size', '23px')
            browser.close()

    def test_dynamic_import_restores_editable_markup_and_blocks_runtime_requests(self):
        from site_screenshots import Resource, snapshot_origin
        from unittest.mock import Mock

        source = 'https://example.org/dynamic'
        html = b'''<!doctype html><html lang="en"><head><style>
          .hydrated {font-size:32px} @media(max-width:599px){.hydrated{font-size:24px}}
          </style><script src="/render.js" defer></script><script src="https://other.example/track.js"></script>
          <script type="importmap">{"imports":{"message":"/lib/message.js"}}</script>
          <script type="module">import 'https://other.example/dependency.js';</script>
          <script type="module" src="/scripts/main.js"></script>
          </head><body><main id="content"></main></body></html>'''
        tracker = Mock(wraps=Resource(b'data', 'text/plain'))
        with (TemporaryDirectory() as directory, browser_server(directory) as server,
              snapshot_origin({'/probe': tracker}) as probe_origin, sync_playwright() as tools):
            script = f'''document.addEventListener('DOMContentLoaded', () => setTimeout(() => {{
                document.querySelector('#content').innerHTML = '<section><h1 class="hydrated">Restored website</h1>' +
                  '<p>Script generated paragraph.</p></section>';
                fetch('{probe_origin}/probe').then(() => document.querySelector('p').textContent='Tracker reached')
                   .catch(() => document.querySelector('p').textContent += ' Offline capture.');
            }}, 75));'''.encode()
            def upstream(url, *_args, **_kwargs):
                if url == source:
                    return html, source, 'utf-8'
                if url == 'https://example.org/render.js':
                    return script, url, 'utf-8'
                if url == 'https://example.org/scripts/main.js':
                    module = b"""import { label } from 'message';
                    if (typeof Worker !== 'undefined') throw new Error('Nested workers are disabled in the import worker');
                    export function suffix() { return new URL('./asset.png', import.meta.url).pathname === '/scripts/asset.png'
                        ? ' included.' : ' from unexpected source.'; }
                    const { details } = await import('./later.js');
                    document.querySelector('#content').insertAdjacentHTML('afterend', '<p>' + label() + details + '</p>');"""
                    return module, url, 'utf-8'
                if url == 'https://example.org/lib/message.js':
                    return (b"import {suffix} from '/scripts/main.js'; export function label() { return 'Module' + suffix(); }",
                            url, 'utf-8')
                if url == 'https://example.org/scripts/later.js':
                    unsafe = f"const local = '{probe_origin}' + '/probe'; await import(local).catch(() => {{}});"
                    return (unsafe.encode() + b" export const details = ' Loaded lazily.';", url, 'utf-8')
                self.fail(f'Unexpected upstream call: {url}')

            launcher = os.environ.get('STUDIO_CHROMIUM')
            worker = os.environ.get('STUDIO_CAPTURE_CHROMIUM') or launcher or tools.chromium.executable_path
            browser = tools.chromium.launch(executable_path=launcher)
            with patch.dict(os.environ, STUDIO_CAPTURE_CHROMIUM=worker), patch('importer.fetch_resource', side_effect=upstream) as fetch:
                page = browser.new_page(viewport={'width': 1440, 'height': 950}, accept_downloads=True)
                page.goto(f'http://127.0.0.1:{server.server_port}', wait_until='networkidle')
                page.get_by_role('button', name='Импорт HTML').click()
                page.get_by_label('Адрес публичной страницы').fill(source)
                page.get_by_label('Выполнить скрипты в изолированном браузере').check()
                page.get_by_role('button', name='Импортировать URL').click()
                result = page.get_by_role('dialog', name='Результат импорта')
                expect(result.get_by_text('Обработано скриптов: 3', exact=False)).to_be_visible(timeout=20000)
                expect(result.get_by_text('Пропущено скриптов: 1', exact=False)).to_be_visible()
                expect(result.get_by_text('завершились ошибкой скрипты: 1', exact=False)).to_be_visible()
                result.get_by_role('button', name='Закрыть').click()
                preview = page.frame_locator('#preview')
                expect(preview.get_by_role('heading', name='Restored website')).to_have_css('font-size', '32px')
                expect(preview.get_by_text('Script generated paragraph. Offline capture.')).to_be_visible()
                expect(preview.get_by_text('Module included. Loaded lazily.')).to_be_visible()
                expect(preview.get_by_text('Tracker reached')).to_have_count(0)
                self.assertEqual([call.args[0] for call in fetch.call_args_list],
                                 [source, 'https://example.org/render.js', 'https://example.org/scripts/main.js',
                                  'https://example.org/lib/message.js', 'https://example.org/scripts/later.js'])
                self.assertTrue(fetch.call_args.kwargs['same_origin'])
                tracker.payload.assert_not_called()
                page.reload(wait_until='networkidle')
                page.locator('#projects').get_by_role('button', name='Restored website', exact=True).click()
                expect(page.get_by_label('Заголовок блока', exact=True)).to_have_value('Restored website')
                page.get_by_label('Заголовок блока', exact=True).fill('Edited import')
                with page.expect_download() as downloaded:
                    page.get_by_role('button', name='Экспорт ZIP').click()
                exported = open_exported_page(browser, downloaded.value.path(), 390)
                expect(exported.get_by_role('heading', name='Edited import')).to_have_css('font-size', '24px')
                expect(exported.get_by_text('Script generated paragraph. Offline capture.')).to_be_visible()
            browser.close()

    def test_screenshot_reconstruction_previews_and_saves_editable_blocks(self):
        import json
        from test_image_processing import raster_fixture

        candidate = {'name': 'Garden workshop', 'description': 'Learn about local plants', 'background': '#204030',
                     'accent': '#98d080', 'text_color': '#ffffff',
                     'blocks': [{'kind': 'hero', 'title': 'Garden workshop', 'body': 'Bring a notebook.', 'align': 'center'},
                                {'kind': 'features', 'title': 'Course topics', 'body': 'Soil|Basics\nDesign|Your plot',
                                 'columns': 3}]}
        with (TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools,
              patch('design_reconstruction.ai_content.generate', return_value=json.dumps(candidate)) as generate):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 950}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}', wait_until='networkidle')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_role('button', name='Импорт HTML').click()
            page.get_by_role('button', name='Реконструкция с AI').click()
            modal = page.get_by_role('dialog', name='Реконструкция с AI')
            modal.get_by_label('Референс', exact=True).select_option('screenshot')
            expect(modal.get_by_label('URL референса', exact=True)).to_be_hidden()
            modal.get_by_label('Снимок страницы').set_input_files(
                {'name': 'reference.png', 'mimeType': 'image/png', 'buffer': raster_fixture()})
            modal.get_by_label('Тема и назначение нового сайта').fill('Plant workshop and garden design')
            modal.get_by_label('Код языка').fill('en')
            modal.get_by_label('Модель', exact=True).fill('test-vision')
            modal.get_by_label('Ключ API').fill('synthetickey')
            modal.get_by_role('button', name='Подготовить проект').click()
            generate.assert_not_called()
            modal.get_by_role('checkbox').check()
            modal.get_by_role('button', name='Подготовить проект').click()
            preview = modal.frame_locator('iframe[title="Черновик нового сайта"]')
            expect(preview.get_by_role('heading', name='Garden workshop')).to_be_visible()
            self.assertEqual(len(server.store.list()), 3)
            self.assertTrue(generate.call_args.kwargs['image'].startswith(b'\xff\xd8\xff'))
            modal.get_by_role('button', name='Сохранить как шаблон').click()
            expect(modal.get_by_role('status')).to_contain_text('Шаблон сохранён')
            self.assertEqual(len(server.store.list()), 3)
            modal.get_by_role('checkbox').check()
            modal.get_by_role('button', name='Подготовить проект').click()
            expect(preview.get_by_role('heading', name='Garden workshop')).to_be_visible()
            modal.get_by_role('button', name='Создать редактируемый проект').click()
            expect(page.locator('#name')).to_have_text('Garden workshop')
            expect(modal).to_be_hidden()
            page.reload(wait_until='networkidle')
            page.locator('#projects').get_by_role('button', name='Garden workshop', exact=True).click()
            expect(page.locator('#name')).to_have_text('Garden workshop')
            page.locator('#blocks').get_by_text('Course topics').click()
            page.get_by_label('Заголовок блока', exact=True).fill('Edited topics')
            page.locator('#save').click()
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            exported = open_exported_page(browser, download.value.path(), 390)
            expect(exported.get_by_role('heading', name='Garden workshop')).to_be_visible()
            expect(exported.get_by_role('heading', name='Edited topics')).to_be_visible()
            self.assertEqual(exported.locator('.cards').evaluate(
                '(element) => getComputedStyle(element).gridTemplateColumns.split(" ").length'), 1)
            browser.close()

    def test_template_library_edit_preview_and_exchange(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            project_buttons = page.locator('#projects button')
            expect(project_buttons).to_have_count(3)
            page.get_by_role('button', name='Предпросмотр шаблона').click()
            expect(page.frame_locator('.template-preview').locator('h1')).to_have_text('Crash Miner')
            page.get_by_role('button', name='Закрыть', exact=True).click()

            page.get_by_role('button', name='Мои шаблоны').click()
            dialog = page.get_by_role('dialog', name='Мои шаблоны')
            dialog.get_by_label('Название шаблона', exact=True).fill('Landing preset')
            dialog.get_by_label('Категория', exact=True).fill('SEO')
            dialog.get_by_label('Теги через запятую', exact=True).fill('Guide, Mobile')
            dialog.get_by_label('Избранное', exact=True).check()
            dialog.get_by_role('button', name='Сохранить текущий проект как шаблон').click()
            expect(dialog.get_by_role('status')).to_have_text('Шаблон сохранён.')
            dialog.get_by_label('Только избранное', exact=True).check()
            dialog.get_by_label('Поиск по названию, категории и тегам').fill('guide')
            dialog.get_by_role('button', name='Открыть предпросмотр').click()
            expect(dialog.frame_locator('iframe').locator('h1')).to_have_text('Aviamasters')
            expect(project_buttons).to_have_count(3)
            with page.expect_download() as download:
                dialog.get_by_role('link', name='Скачать ZIP библиотеки').click()
            dialog.get_by_label('Импортировать ZIP библиотеки').set_input_files({
                'name': 'library.zip', 'mimeType': 'application/zip',
                'buffer': Path(download.value.path()).read_bytes(),
            })
            expect(dialog.get_by_role('status')).to_have_text('Импортировано шаблонов: 1')
            expect(dialog.get_by_label('Сохранённый шаблон', exact=True).locator('option')).to_have_count(2)
            dialog.get_by_label('Название нового проекта').fill('Created from library')
            dialog.get_by_role('button', name='Создать проект', exact=True).click()
            expect(page.locator('#name')).to_have_text('Created from library')
            expect(project_buttons).to_have_count(4)
            browser.close()

    def test_saved_cluster_plan_assigns_future_page_and_splits_terms(self):
        from test_cluster_plans import SAMPLE

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='GEO Research').click()
            geo = page.get_by_role('dialog', name='GEO Research')
            geo.get_by_label('Файл CSV или Excel', exact=True).set_input_files({
                'name': 'keyword-plan.csv', 'mimeType': 'text/csv', 'buffer': SAMPLE,
            })
            geo.get_by_role('button', name='Загрузить CSV или Excel').click()
            expect(geo.get_by_role('status')).to_have_text('Строки 1–4 из 4')
            geo.get_by_role('button', name='Закрыть', exact=True).click()

            page.get_by_role('button', name='План кластеров', exact=True).click()
            dialog = page.get_by_role('dialog', name='План кластеров')
            expect(dialog.get_by_role('status')).to_have_text('Кластеров: 3')
            dialog.get_by_text('how to use a site · en', exact=False).click()
            panel = dialog.locator('details[open]')
            panel.get_by_label('Название кластера', exact=True).fill('Site guide')
            panel.get_by_label('Адрес будущей страницы').fill('site-guide')
            panel.get_by_role('button', name='Сохранить кластер').click()
            expect(dialog.get_by_role('status')).to_contain_text('изменения сохранены')
            panel.get_by_label('how use a site tutorial', exact=False).check()
            panel.get_by_label('Название нового кластера').fill('Site tutorial')
            panel.get_by_role('button', name='Перенести выбранные запросы').click()
            expect(dialog.get_by_role('status')).to_contain_text('Кластеров: 4')
            expect(dialog.get_by_text('Site tutorial · en', exact=False)).to_be_visible()
            dialog.get_by_role('button', name='Закрыть', exact=True).click()
            page.get_by_role('button', name='План кластеров', exact=True).click()
            expect(dialog.get_by_text('site-guide.html', exact=False)).to_be_visible()
            with page.expect_download() as csv:
                dialog.get_by_role('button', name='Скачать план CSV').click()
            data = Path(csv.value.path()).read_text(encoding='utf-8-sig')
            self.assertIn('Manual CSV,site-guide', data)
            self.assertIn('Site tutorial', data)
            dialog.get_by_label('Название черновика').fill('Plan draft')
            dialog.get_by_role('button', name='Создать черновик сайта').click()
            expect(page.locator('#name')).to_have_text('Plan draft')
            expect(page.locator('#pages option')).to_have_count(2)
            page.locator('#pages').select_option('site-guide')
            expect(page.frame_locator('#preview').locator('h1')).to_have_text('Site guide')
            browser.close()

    def test_game_discovery_and_watchlist_keep_source_and_trends_after_reopen(self):
        url = 'https://studio.example/games/releases.rss'
        rss = (b'<rss version="2.0"><channel><item><title>Orbit Run</title><link>/orbit</link>'
               b'<category>Arcade</category><pubDate>Thu, 8 Oct 2026 10:00:00 GMT</pubDate>'
               b'<description>Studio release report</description></item></channel></rss>')
        with (TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools,
              patch('game_discovery.fetch_resource', return_value=(rss, url, 'utf-8')) as fetch):
            import research

            data = b'country,language,engine,source,date,query,volume,relation,seed_query\nGB,en,google,Demo,2026-10-01,Orbit Run,10,,\nGB,en,google,Demo,2026-10-08,Orbit Run,25,,\nGB,en,google,Demo,2026-10-08,Orbit Run tips,2,related,Orbit Run'
            with server.store.connect() as db:
                research.save_dataset(db, 'Orbit research', research.read_csv(data))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            catalog = page.get_by_role('button', name='Каталог игр', exact=True)
            catalog.click()
            dialog = page.get_by_role('dialog', name='Каталог игр')
            dialog.get_by_role('button', name='Новые релизы', exact=True).click()
            dialog.get_by_label('Разработчик ленты').fill('Example Studio')
            dialog.get_by_label('Публичная лента RSS, Atom или JSON Feed').fill(url)
            dialog.get_by_role('button', name='Добавить источник').click()
            dialog.get_by_label('Проверять ленту при запущенной Studio').select_option('24')
            dialog.get_by_role('button', name='Сохранить расписание').click()
            expect(dialog.get_by_text('Расписание сохранено.')).to_be_visible()
            scan = dialog.get_by_role('button', name='Проверить ленту')
            scan.click()
            expect(catalog).to_have_text('Каталог игр · Новых записей: 1')
            dialog.get_by_label('Файл ленты UTF-8').set_input_files({
                'name': 'release.rss', 'mimeType': 'application/rss+xml', 'buffer': rss,
            })
            dialog.get_by_role('button', name='Импортировать ленту').click()
            expect(dialog.get_by_text('Новых записей: 0. Прочитано из файла: 1.')).to_be_visible()
            dialog.get_by_text('Orbit Run · Example Studio · Arcade', exact=True).click()
            expect(dialog.get_by_text('Дата публикации в ленте: 2026-10-08')).to_be_visible()
            expect(dialog.get_by_role('link', name='Запись у источника')).to_have_attribute('href', 'https://studio.example/orbit')
            dialog.get_by_role('button', name='Подготовить карточку').click()
            expect(dialog.get_by_label('Официальный источник')).to_have_value('https://studio.example/orbit')
            expect(dialog.get_by_label('Дата выпуска', exact=True)).to_have_value('')
            dialog.get_by_label('Следить за игрой').check()
            dialog.get_by_label('В избранное').check()
            dialog.get_by_role('button', name='Сохранить карточку').click()
            history = dialog.get_by_role('button', name='История интереса')
            history.click()
            dialog.get_by_label('Исследование GEO').select_option(label='Orbit research')
            dialog.get_by_label('Период', exact=True).select_option('7')
            dialog.get_by_label('Отслеживать следующие импорты').check()
            dialog.get_by_role('button', name='Сохранить и сравнить').click()
            expect(dialog.get_by_text('Рост · GB · en · google · Demo · 10 → 25')).to_be_visible()
            dialog.get_by_text('Связанные запросы · 1', exact=True).click()
            expect(dialog.get_by_text('Orbit Run tips · GB · en · google · Demo · 2026-10-08')).to_be_visible()
            page.reload()
            catalog.click()
            dialog.get_by_label('Список', exact=True).select_option('favorite')
            dialog.get_by_label('Фильтр по разработчику').fill('Example')
            dialog.get_by_label('Фильтр по жанру').fill('Arcade')
            dialog.get_by_role('button', name='Найти', exact=True).click()
            dialog.get_by_role('button', name='Orbit Run · Example Studio · Arcade').click()
            history.click()
            expect(dialog.get_by_label('Поисковый запрос игры')).to_have_value('Orbit Run')
            expect(dialog.get_by_text('Рост · GB · en · google · Demo · 10 → 25')).to_be_visible()
            dialog.get_by_role('button', name='Закрыть', exact=True).click()
            page.get_by_role('button', name='GEO Research', exact=True).click()
            geo = page.get_by_role('dialog')
            geo.get_by_label('Название исследования', exact=True).fill('Orbit research')
            geo.get_by_label('Файл CSV или Excel').set_input_files(dict(name='daily.csv', mimeType='text/csv',
                buffer=b'country,language,engine,source,date,query,volume\nGB,en,google,Demo,2026-10-10,Orbit Run,40'))
            geo.get_by_role('button', name='Загрузить CSV или Excel').click()
            expect(geo.get_by_role('status')).to_have_text('Строки 1–1 из 1')
            geo.get_by_role('button', name='Закрыть', exact=True).click()
            catalog.click()
            dialog.get_by_role('button', name='Изменения интереса (1)').click()
            expect(dialog.get_by_text('Частотность · 2026-10-08: 25 → 2026-10-10: 40')).to_be_visible()
            dialog.get_by_role('button', name='Отметить прочитанным').click()
            expect(dialog.get_by_text('Новых изменений пока нет.')).to_be_visible()
            fetch.assert_called_once()
            browser.close()

    def test_portable_profile_download_and_restore_in_separate_profile(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            server.open_profile = Mock()
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Резервная копия профиля', exact=True).click()
            dialog = page.get_by_role('dialog', name='Резервная копия профиля')
            with page.expect_download() as downloaded:
                dialog.get_by_role('button', name='Скачать ZIP профиля').click()
            archive = downloaded.value
            self.assertEqual(archive.suggested_filename, 'SEOHubStudio-profile.zip')
            local = Path(directory) / 'test-download.zip'
            archive.save_as(local)
            dialog.get_by_label('ZIP профиля для восстановления').set_input_files(local)
            dialog.get_by_role('button', name='Восстановить в отдельный профиль').click()
            expect(dialog.get_by_role('status')).to_have_text('Восстановленный профиль готов.')
            profile = Path(dialog.get_by_label('Путь к восстановленному профилю').input_value())
            self.assertEqual(profile.parent, Path(directory, 'restored-profiles').resolve())
            dialog.get_by_role('button', name='Открыть в новом окне').click()
            expect(dialog.get_by_role('status')).to_have_text('Запущено новое окно Studio.')
            server.open_profile.assert_called_once_with(profile)
            with make_server(profile) as restored:
                self.assertEqual(restored.store.list(), server.store.list())
            browser.close()

    def test_scheduled_profile_copy_is_listed_and_restores_without_upload(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            opener = page.get_by_role('button', name='Резервная копия профиля', exact=True)
            opener.click()
            dialog = page.get_by_role('dialog', name='Резервная копия профиля')
            dialog.get_by_label('Период копирования').select_option('7')
            dialog.get_by_label('Хранить последних копий').select_option('3')
            dialog.get_by_role('button', name='Сохранить расписание копий').click()
            expect(dialog.get_by_role('status')).to_have_text('Расписание сохранено.')
            saved = dialog.get_by_role('button', name='Скачать сохранённую копию')
            expect(saved).to_be_visible(timeout=20000)
            with page.expect_download() as downloaded:
                saved.click()
            self.assertRegex(downloaded.value.suggested_filename, r'^SEOHubStudio-\d{8}-\d{6}-[a-f0-9]{12}\.zip$')
            dialog.get_by_role('button', name='Восстановить сохранённую копию').click()
            expect(dialog.get_by_role('status')).to_have_text('Восстановленный профиль готов.')
            profile = Path(dialog.get_by_label('Путь к восстановленному профилю').input_value())
            self.assertEqual(profile.parent, Path(directory, 'restored-profiles').resolve())
            with make_server(profile) as restored:
                self.assertEqual(restored.store.list(), server.store.list())
                self.assertEqual(restored.profile_scheduler.status()['settings']['keep'], 3)
            page.reload()
            opener.click()
            expect(dialog.get_by_label('Период копирования')).to_have_value('7')
            expect(saved).to_be_visible()
            browser.close()

    def test_period_trends_and_forecast_with_explicit_exposure(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='GEO Research').click()
            dialog = page.get_by_role('dialog', name='GEO Research')
            dialog.get_by_label('Файл CSV или Excel', exact=True).set_input_files({
                'name': 'demand.csv', 'mimeType': 'text/csv',
                'buffer': (b'country,language,engine,query,source,date,volume,interest,interest_scale\n'
                           b'BR,en,google,Website,Local CSV,2026-10-07,500,20,Series A\n'
                           b'BR,en,google,Website,Local CSV,2026-10-14,90,70,Series A\n'),
            })
            dialog.get_by_role('button', name='Загрузить CSV или Excel').click()
            expect(dialog.get_by_role('status')).to_have_text('Строки 1–2 из 2')
            dialog.get_by_role('button', name='Динамика спроса').click()
            dialog.get_by_label('Период сравнения', exact=True).select_option('7')
            dialog.get_by_label('Показатель', exact=True).select_option('interest')
            dialog.get_by_role('button', name='Сравнить периоды').click()
            expect(dialog.get_by_role('status')).to_contain_text('Индекс интереса')
            dialog.get_by_text('Website · BR · en · google · Local CSV · Series A').click()
            expect(dialog.get_by_text('Среднее: 20 → 70 · Рост: 50')).to_be_visible()
            dialog.get_by_role('button', name='Сценарии трафика').click()
            for label, value in [('Частотность за период', '1000'), ('Доля поисков с показом, %', '50'),
                                 ('Консервативный CTR, %', '1'), ('Базовый CTR, %', '2'),
                                 ('Оптимистичный CTR, %', '4')]:
                dialog.get_by_label(label, exact=True).fill(value)
            dialog.get_by_role('button', name='Рассчитать').click()
            expect(dialog.get_by_text('Консервативный · 5 | Базовый · 10 | Оптимистичный · 20',
                                      exact=False)).to_be_visible()
            browser.close()

    def test_geo_live_sources_reopen_parameters_and_combine_evidence(self):
        def report(provider, path, token, body=None):
            self.assertEqual(token, 'synthetic_source_oauth_token')
            if provider == 'google':
                return {'rows': [{'keys': ['garden gsc', 'bra', 'MOBILE'], 'clicks': 8, 'impressions': 120}]}
            if path == '/v4/user':
                return {'user_id': 81}
            self.assertEqual(body['region_ids'], [1])
            return {'count': 1, 'text_indicator_to_statistics': [{
                'text_indicator': {'type': 'QUERY', 'value': 'garden yandex'}, 'statistics': [
                    {'date': '2026-11-20', 'field': 'DEMAND', 'value': 35},
                    {'date': '2026-11-20', 'field': 'IMPRESSIONS', 'value': 60},
                ]}]}

        with (TemporaryDirectory() as directory, browser_server(directory) as server,
              patch('analytics.request', side_effect=report) as request, sync_playwright() as tools):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 950}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            open_research = page.get_by_role('button', name='GEO Research', exact=True)
            open_research.click()
            research_dialog = page.get_by_role('dialog', name='GEO Research')
            source = research_dialog.get_by_text('Загрузить данные поисковой системы', exact=True)
            source.click()
            research_dialog.get_by_label('Период API от').fill('2026-11-15')
            research_dialog.get_by_label('Период API до').fill('2026-11-20')
            research_dialog.get_by_label('Название отчёта API').fill('Google evidence')
            research_dialog.get_by_label('Ресурс поисковой системы').fill('sc-domain:example.org')
            research_dialog.get_by_label('Страны отчёта').fill('BR')
            secret = research_dialog.get_by_label('OAuth Access Token', exact=True)
            secret.fill('synthetic_source_oauth_token')
            load_report = research_dialog.get_by_role('button', name='Загрузить отчёт API')
            load_report.click()
            expect(research_dialog.get_by_role('cell', name='garden gsc', exact=True)).to_be_visible()
            expect(research_dialog.get_by_role('columnheader', name='Показы сайта', exact=True)).to_be_visible()
            expect(secret).to_have_value('')

            page.reload()
            open_research.click()
            source.click()
            restore = research_dialog.get_by_role('button', name='Подставить параметры выбранного отчёта')
            restore.click()
            expect(research_dialog.get_by_label('Ресурс поисковой системы')).to_have_value('sc-domain:example.org')
            expect(research_dialog.get_by_label('Страны отчёта')).to_have_value('BR')
            expect(secret).to_have_value('')
            self.assertEqual(request.call_count, 1)

            research_dialog.get_by_label('Источник GEO').select_option('yandex')
            research_dialog.get_by_label('Регион Яндекс Вебмастера').select_option('1')
            research_dialog.get_by_label('Название отчёта API').fill('Yandex evidence')
            research_dialog.get_by_label('Ресурс поисковой системы').fill('https:example.org:443')
            secret.fill('synthetic_source_oauth_token')
            load_report.click()
            expect(research_dialog.get_by_role('columnheader', name='Спрос за день', exact=True)).to_be_visible()
            expect(research_dialog.get_by_role('cell', name='garden yandex', exact=True)).to_be_visible()

            research_dialog.get_by_text('Объединить наборы', exact=True).click()
            research_dialog.get_by_label('Наборы для объединения').select_option(label=['Google evidence', 'Yandex evidence'])
            research_dialog.get_by_label('Название объединённого исследования').fill('Combined evidence')
            research_dialog.get_by_role('button', name='Создать объединённое исследование').click()
            expect(research_dialog.get_by_role('cell', name='garden gsc', exact=True)).to_be_visible()
            expect(research_dialog.get_by_role('cell', name='garden yandex', exact=True)).to_be_visible()
            with page.expect_download() as downloaded:
                research_dialog.get_by_role('button', name='Скачать Excel').click()
            with ZipFile(downloaded.value.path()) as book:
                strings = book.read('xl/sharedStrings.xml')
                self.assertIn(b'Google Search Console', strings)
                self.assertIn('Яндекс Вебмастер'.encode(), strings)
            with server.store.connect() as db:
                self.assertNotIn('synthetic_source_oauth_token', '\n'.join(db.iterdump()))
            self.assertEqual(request.call_count, 3)
            browser.close()

    def test_geo_comparison_persists_filters_and_exports_excel_and_a_project(self):
        from test_research import HEADER

        payload = (HEADER + ',volume\n'
                   'BR,pt-BR,google,horta urbana,Search evidence,2026-11-25,80\n'
                   'MX,es-MX,google,huerto urbano,Search evidence,2026-11-25,50\n'
                   'ID,id,yandex,kebun kota,Yandex evidence,2026-11-25,30').encode('utf-8')
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 950}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            open_research = page.get_by_role('button', name='GEO Research', exact=True)
            open_research.click()
            research = page.get_by_role('dialog', name='GEO Research')
            research.get_by_label('Файл CSV или Excel').set_input_files({'name': 'Markets.csv', 'mimeType': 'text/csv',
                                                              'buffer': payload})
            research.get_by_role('button', name='Загрузить CSV или Excel').click()
            expect(research.get_by_label('Сохранённые исследования')).not_to_have_value('')
            research.get_by_label('Региональный пресет').select_option('Латинская Америка')
            research.get_by_label('Добавить страну').select_option('ID')
            expect(research.get_by_label('GEO', exact=True)).to_have_value('BR, MX, AR, CO, CL, PE, VE, ID')
            research.get_by_text('Веса и методика Opportunity Score', exact=True).click()
            research.get_by_label('Спрос', exact=True).fill('3')
            research.get_by_text('Сохранённые сравнения', exact=True).click()
            research.get_by_label('Название сравнения').fill('Два региона')
            research.get_by_role('button', name='Сохранить сравнение').click()
            expect(research.get_by_text('Сравнение сохранено.', exact=True)).to_be_visible()

            page.reload()
            open_research.click()
            research.get_by_text('Сохранённые сравнения', exact=True).click()
            research.get_by_label('Сохранённое сравнение').select_option(label='Два региона')
            research.get_by_text('Сводка по странам', exact=True).click()
            expect(research.get_by_role('cell', name='Индонезия (ID)', exact=True)).to_be_visible()
            expect(research.get_by_label('Спрос', exact=True)).to_have_value('3')
            with page.expect_download() as downloaded:
                research.get_by_role('button', name='Скачать Excel', exact=True).click()
            self.assertEqual(downloaded.value.suggested_filename, 'geo-research.xlsx')
            with ZipFile(downloaded.value.path()) as book:
                self.assertIn(b'Yandex evidence', book.read('xl/sharedStrings.xml'))
            research.get_by_role('button', name='Создать черновик · huerto urbano · MX', exact=True).click()
            expect(page.locator('#name')).to_have_text('huerto urbano · MX')
            entry = next(item for item in server.store.list() if item['name'] == 'huerto urbano · MX')
            self.assertEqual(server.store.get(entry['id'])['lang'], 'es-MX')
            browser.close()

    def test_search_intent_displays_evidence_and_reopens_saved_batch(self):
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Намерения запросов').click()
            panel = page.get_by_role('dialog')
            panel.get_by_label('Страна исследования').select_option('UA')
            panel.get_by_label('Запросы по одному на строку').fill('studio sign in\ncompare price')
            panel.get_by_role('button', name='Проанализировать и сохранить').click()
            panel.get_by_text('compare price · Сравнительное', exact=True).click()
            expect(panel.get_by_text('Коммерческое · признаки: price')).to_be_visible()
            panel.get_by_label('Допустимость тематики').select_option('allowed')
            panel.get_by_role('button', name='Проанализировать и сохранить').click()
            expect(panel.get_by_text('compare price · Смешанное', exact=True)).to_be_visible()
            page.reload()
            page.get_by_role('button', name='Намерения запросов').click()
            expect(panel.get_by_label('Страна исследования')).to_have_value('UA')
            expect(panel.get_by_text('studio sign in · Навигационное')).to_be_visible()
            panel.get_by_label('Страна исследования').select_option('GB')
            expect(panel.get_by_label('Допустимость тематики')).to_have_value('unknown')
            browser.close()

    def test_keyword_research_and_competition_share_imported_evidence(self):
        from test_keyword_research import SAMPLE

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='GEO Research').click()
            report = page.get_by_role('dialog', name='GEO Research')
            report.get_by_label('Файл CSV или Excel', exact=True).set_input_files({
                'name': 'keywords.csv', 'mimeType': 'text/csv', 'buffer': SAMPLE,
            })
            report.get_by_role('button', name='Загрузить CSV или Excel').click()
            expect(report.get_by_role('status')).to_have_text('Строки 1–4 из 4')
            report.get_by_role('button', name='Исследование запросов').click()
            report.get_by_label('Тип запроса', exact=True).select_option('question')
            report.get_by_role('button', name='Показать результаты').click()
            expect(report.get_by_role('status')).to_have_text('Результатов: 1')
            expect(report.get_by_text('How to create a site?', exact=True)).to_be_visible()

            report.get_by_role('button', name='Низкая конкуренция').click()
            expect(report.get_by_role('status')).to_contain_text('Результатов: 1 · неполных наблюдений: 1')
            expect(report.get_by_text('How to create a site? · 20/100', exact=True)).to_be_visible()
            with page.expect_download() as downloaded:
                report.get_by_role('button', name='Скачать результаты CSV').click()
            csv = Path(downloaded.value.path()).read_text(encoding='utf-8-sig')
            self.assertIn('organic_score,serp_quality', csv)
            self.assertIn('How to create a site?', csv)
            self.assertNotIn('Best site editing tool', csv)
            with page.expect_download() as excel:
                report.get_by_role('button', name='Скачать результаты Excel').click()
            with ZipFile(excel.value.path()) as archive:
                strings = archive.read('xl/sharedStrings.xml')
                self.assertIn(b'organic_score', strings)
                self.assertNotIn(b'Best site editing tool', strings)
            report.get_by_label('Файл CSV или Excel').set_input_files(dict(
                name='filtered.xlsx', mimeType='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                buffer=excel.value.path().read_bytes()))
            report.get_by_role('button', name='Загрузить CSV или Excel').click()
            expect(report.get_by_role('status')).to_have_text('Строки 1–1 из 1')
            browser.close()

    def test_excluding_page_from_index_changes_export(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='SEO', exact=True).click()
            page.get_by_label('Публичный адрес', exact=True).fill('https://example.org/')
            page.get_by_label('Исключить эту страницу из индекса', exact=True).check()
            page.get_by_role('button', name='Проверить весь сайт').click()
            expect(page.get_by_role('dialog')).to_contain_text('Исключены из индекса: index.html')
            page.get_by_role('button', name='Закрыть', exact=True).click()
            with page.expect_download() as exported:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(exported.value.path()) as archive:
                self.assertIn(b'name="robots" content="noindex"', archive.read('index.html'))
                self.assertNotIn('sitemap.xml', archive.namelist())
                self.assertIn('404.html', archive.namelist())
            page.reload()
            page.get_by_role('button', name='SEO', exact=True).click()
            expect(page.get_by_label('Исключить эту страницу из индекса', exact=True)).to_be_checked()
            browser.close()

    def test_dashboard_charts_kept_daily_observations(self):
        import analytics
        from test_site_dashboard import DAILY

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            avi = next(row for row in server.store.list() if row['name'] == 'Aviamasters')
            with server.store.connect() as db:
                analytics.save_report(db, avi['id'], DAILY)
                analytics.save_report(db, avi['id'], dict(DAILY, dimension='query', rows=[]))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Сводка проектов', exact=True).click()
            dashboard = page.get_by_role('dialog', name='Сводка проектов')
            dashboard.get_by_label('Проект сводки', exact=True).select_option(avi['id'])
            dashboard.get_by_label('Период сводки', exact=True).select_option('7')
            dashboard.get_by_label('Дата окончания периода').fill('2026-10-14')
            dashboard.get_by_role('button', name='Обновить сводку').click()
            expect(dashboard.get_by_role('status')).to_have_text('2026-10-08 — 2026-10-14')
            expect(dashboard.get_by_text('Клики · 10', exact=True)).to_be_visible()
            expect(dashboard.get_by_text('Дней с наблюдениями: 2')).to_be_visible()
            expect(dashboard.get_by_role('img', name='Клики по дням · sc-domain:example.org')).to_be_visible()
            dashboard.get_by_label('Показатель графика').select_option('position')
            expect(dashboard.get_by_role('img', name='Средняя позиция по дням · sc-domain:example.org')).to_be_visible()
            dashboard.get_by_text('Дневные значения', exact=True).click()
            expect(dashboard.get_by_role('table').locator('tbody tr')).to_have_count(2)
            browser.close()

    def test_yandex_history_loads_into_dashboard_with_engine_and_device(self):
        history = {'indicators': {
            'TOTAL_SHOWS': [{'date': '2026-10-14T00:00:00.000+03:00', 'value': 30}],
            'TOTAL_CLICKS': [{'date': '2026-10-14T00:00:00.000+03:00', 'value': 7}],
        }}
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            origin = f'http://127.0.0.1:{server.server_port}'
            page.goto(origin)
            expect(page.locator('#name')).to_have_text('Aviamasters')
            avi = next(row for row in server.store.list() if row['name'] == 'Aviamasters')
            page.route('**/api/analytics/' + avi['id'], lambda request: request.fulfill(status=503))
            page.get_by_role('button', name='Аналитика сайта', exact=True).click()
            report = page.get_by_role('dialog', name='Аналитика сайта')
            expect(report.get_by_role('status')).to_contain_text('Не удалось открыть сохранённые отчёты.')
            report.get_by_label('Провайдер').select_option('yandex')
            report.get_by_label('Ресурс').fill('https:example.org:443')
            report.get_by_label('OAuth Access Token').fill('sample-token')
            report.get_by_label('Группировка отчёта').select_option('date')
            report.get_by_label('Устройства Яндекс').select_option('MOBILE')
            report.get_by_label('Начало', exact=True).fill('2026-10-08')
            report.get_by_label('Конец', exact=True).fill('2026-10-14')
            with patch('analytics.request', side_effect=[{'user_id': 42}, history]):
                report.get_by_role('button', name='Загрузить отчёт').click()
                expect(report.get_by_role('cell', name='2026-10-14')).to_be_visible()
            expect(report.get_by_label('OAuth Access Token')).to_have_value('')
            report.get_by_role('button', name='Закрыть').click()
            page.get_by_role('button', name='Сводка проектов', exact=True).click()
            dashboard = page.get_by_role('dialog', name='Сводка проектов')
            dashboard.get_by_label('Дата окончания периода').fill('2026-10-14')
            dashboard.get_by_label('Поисковая система').select_option('yandex')
            dashboard.get_by_role('button', name='Обновить сводку').click()
            expect(dashboard.get_by_label('Источник поисковых данных').locator('option')).to_have_text(
                'Aviamasters · Яндекс Вебмастер · https:example.org:443 · Телефоны')
            expect(dashboard.get_by_text('Клики · 7', exact=True)).to_be_visible()
            expect(dashboard.get_by_role('img', name='Клики по дням · https:example.org:443')).to_be_visible()
            dashboard.get_by_label('Поисковая система').select_option('google')
            dashboard.get_by_role('button', name='Обновить сводку').click()
            expect(dashboard.get_by_label('Источник поисковых данных')).to_be_disabled()
            browser.close()

    def test_ga4_traffic_is_displayed_after_reload(self):
        from test_traffic_analytics import ga4_report

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            origin = f'http://127.0.0.1:{server.server_port}'
            page.goto(origin)
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_role('button', name='Аналитика сайта', exact=True).click()
            report = page.get_by_role('dialog', name='Аналитика сайта')
            report.get_by_label('Провайдер').select_option('ga4')
            report.get_by_label('Ресурс').fill('1234')
            report.get_by_label('OAuth Access Token').fill('sample-token')
            report.get_by_label('Начало', exact=True).fill('2026-10-08')
            report.get_by_label('Конец', exact=True).fill('2026-10-14')
            expect(report.get_by_label('Группировка отчёта')).to_be_hidden()
            with patch('analytics.request', return_value=ga4_report(24, 8)):
                report.get_by_role('button', name='Загрузить отчёт').click()
                expect(report.get_by_role('cell', name='24', exact=True)).to_be_visible()
            page.reload()
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_role('button', name='Сводка проектов', exact=True).click()
            dashboard = page.get_by_role('dialog', name='Сводка проектов')
            dashboard.get_by_label('Дата окончания периода').fill('2026-10-14')
            dashboard.get_by_role('button', name='Обновить сводку').click()
            expect(dashboard.get_by_label('Источник трафика').locator('option')).to_have_text(
                'Aviamasters · Google Analytics 4 · 1234')
            expect(dashboard.get_by_text('Органические визиты · 24')).to_be_visible()
            expect(dashboard.get_by_text('Переходы по внешним ссылкам · 12')).to_be_visible()
            expect(dashboard.get_by_text('Запрос выполнен', exact=False)).to_be_visible()
            dashboard.get_by_label('Показатель трафика').select_option('outbound_clicks')
            expect(dashboard.get_by_role('img', name='Переходы по внешним ссылкам по дням · 1234')).to_be_visible()
            browser.close()

    def test_hosting_comparison_shows_sources_and_filters_commercial_terms_offline(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 375, 'height': 800})
            origin = f'http://127.0.0.1:{server.server_port}'
            page.goto(origin)
            expect(page.locator('#name')).to_have_text('Aviamasters')
            external = []
            page.on('request', lambda request: external.append(request.url) if not request.url.startswith(origin + '/') else None)
            page.get_by_role('button', name='Сравнить хостинги').click()
            comparison = page.get_by_role('dialog', name='Сравнение хостингов')
            expect(comparison.locator('time')).to_have_attribute('datetime', '2026-11-27')
            table = comparison.get_by_role('table', name='Тарифы и условия размещения')
            expect(table.get_by_role('columnheader')).to_have_count(7)
            expect(table.get_by_role('rowheader')).to_have_text([
                'Стоимость', 'Ограничения', 'Трафик', 'Количество проектов', 'Собственные домены',
                'SSL', 'CDN', 'Коммерческое использование', 'Допустимое использование', 'Официальные источники',
            ])
            expect(table.get_by_text('Только личное некоммерческое использование')).to_be_visible()
            expect(table.get_by_text('Мягкий лимит 100 ГБ в месяц')).to_be_visible()
            expect(table.get_by_text('100 проектов на аккаунт')).to_be_visible()
            scroll = comparison.get_by_role('region', name='Таблица сравнения хостингов')
            scroll.evaluate('(region) => { region.scrollLeft = region.scrollWidth; }')
            self.assertGreater(scroll.evaluate('(region) => region.scrollLeft'), 0)

            commercial = comparison.get_by_label('Коммерческое использование', exact=True)
            commercial.select_option('restricted')
            expect(table.get_by_role('columnheader')).to_have_text(['Условие', 'Vercel Hobby', 'GitHub Pages Free'])
            commercial.select_option('conditional')
            expect(table.get_by_role('columnheader')).to_have_text([
                'Условие', 'Cloudflare Pages Free', 'Свой статический хостинг (ZIP)', 'Свой VPS (SFTP)',
            ])
            commercial.select_option('allowed')
            expect(table.get_by_role('columnheader')).to_have_text(['Условие', 'Vercel Pro'])
            expect(comparison.get_by_role('status')).to_have_text('Вариантов: 1')
            terms = table.get_by_role('link', name='Допустимое использование', exact=True)
            expect(terms).to_have_attribute('href', 'https://vercel.com/legal/acceptable-use-policy')
            expect(terms).to_have_attribute('rel', 'noopener noreferrer')
            comparison.get_by_role('button', name='Закрыть').click()
            page.get_by_role('button', name='Сравнить хостинги').click()
            expect(table.get_by_role('columnheader')).to_have_count(7)
            self.assertEqual(external, [])
            browser.close()

    def test_site_center_organizes_and_builds_only_selected_sites(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_role('button', name='Центр сайтов', exact=True).click()
            center = page.get_by_role('dialog', name='Центр сайтов')
            expect(center.get_by_text('Проекты · 3', exact=True)).to_be_visible()
            center.get_by_role('button', name='Параметры сайта Crash Miner', exact=True).click()
            center.get_by_label('Папка', exact=True).fill('Archive folder')
            center.get_by_label('В архиве', exact=True).check()
            center.get_by_role('button', name='Сохранить параметры').click()
            expect(center.get_by_role('status')).to_have_text('Параметры сохранены.')
            expect(center.get_by_text('Проекты · 2', exact=True)).to_be_visible()

            center.get_by_label('Выбрать сайт Aviamasters', exact=True).check()
            center.get_by_role('button', name='Проверить выбранные сайты').click()
            expect(center.get_by_role('status')).to_have_text('Проверено сайтов: 1')
            with page.expect_download() as downloaded:
                center.get_by_role('button', name='Собрать выбранные сайты').click()
            with ZipFile(downloaded.value.path()) as bundle:
                files = bundle.namelist()
                self.assertEqual(len({name.split('/')[0] for name in files}), 1)
                self.assertTrue(any(name.startswith('aviamasters-') and name.endswith('/index.html') for name in files))
            center.get_by_label('Показывать', exact=True).select_option('archived')
            center.get_by_role('button', name='Показать сайты').click()
            expect(center.get_by_text('Archive folder', exact=True)).to_be_visible()
            expect(center.get_by_role('button', name='Crash Miner', exact=True)).to_be_visible()
            center.get_by_role('button', name='Оформление выбранных сайтов').click()
            bulk = page.get_by_role('dialog', name='Массовое оформление')
            expect(bulk.get_by_label('Aviamasters', exact=True)).to_be_checked()
            expect(bulk.get_by_label('Crash Miner', exact=True)).not_to_be_checked()
            browser.close()

    def test_bulk_repairs_and_component_replacement_apply_the_preview(self):
        import components
        from presets import block, project

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            draft = project('Repair case', '', '#123456', '#ffffff', [
                block('hero', body='Summary for the guide.'), block('text', 'Old section', 'Old details'),
                block('text', 'Reviewed section', 'Reviewed details'),
            ])
            draft['title'] = ''
            site = server.store.create(draft)
            with server.store.connect() as db:
                components.save(db, site, {'name': 'Reviewed', 'block': site['blocks'][2]['id']})
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Repair case', exact=True).click()
            page.get_by_role('button', name='Проверить весь сайт').click()
            page.get_by_role('dialog', name='SEO-аудит всего сайта').get_by_role(
                'button', name='Открыть безопасные исправления').click()
            modal = page.get_by_role('dialog', name='Массовые исправления')
            preview = modal.get_by_role('button', name='Предпросмотр обновления')
            apply = modal.get_by_role('button', name='Создать копии и применить')
            preview.click()
            expect(modal.get_by_text('Заголовок H1', exact=False)).to_be_visible()
            self.assertEqual(server.store.get(site['id'])['title'], '')
            apply.click()
            expect(modal.get_by_role('status')).to_have_text('Обновлено проектов: 1')
            self.assertEqual(server.store.get(site['id'])['title'], 'Repair case')

            modal.get_by_label('Действие', exact=True).select_option('component')
            modal.get_by_role('button', name='Найти блоки для замены').click()
            modal.get_by_label('Repair case · Repair case · Old section', exact=True).check()
            preview.click()
            expect(modal.get_by_text('Old details → Reviewed details', exact=False)).to_be_visible()
            apply.click()
            expect(modal.get_by_role('status')).to_have_text('Обновлено проектов: 1')
            saved = server.store.get(site['id'])
            self.assertEqual(saved['blocks'][1]['id'], site['blocks'][1]['id'])
            self.assertEqual(saved['blocks'][1]['title'], 'Reviewed section')
            self.assertEqual(saved['blocks'][2], site['blocks'][2])
            browser.close()

    def test_link_checks_for_selected_sites_and_persisted_history(self):
        address = 'https://bgaming.com/games/aviamasters'
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.route('**/api/site-center/list', lambda response: response.fulfill(status=503), times=1)
            page.get_by_role('button', name='Центр сайтов', exact=True).click()
            center = page.get_by_role('dialog', name='Центр сайтов')
            expect(center.get_by_role('status')).to_have_text('Ошибка 503')
            center.get_by_role('button', name='Показать сайты').click()
            center.get_by_label('Выбрать сайт Aviamasters', exact=True).check()
            check = center.get_by_role('button', name='Проверить ссылки выбранных сайтов')
            with patch('link_checks.public_status', return_value={'status': 'broken', 'chain': [302, 404]}) as network:
                check.click()
                expect(center.get_by_role('status')).to_have_text('Проверка сохранена · сайтов 1')
                network.assert_not_called()
                center.get_by_label('Проверить внешние URL по сети').check()
                check.click()
                expect(center.get_by_text(address, exact=False)).to_contain_text('302 → 404')
                network.assert_called_once_with(address)
            page.reload()
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_role('button', name='Менеджер ссылок', exact=True).click()
            manager = page.get_by_role('dialog', name='Менеджер ссылок')
            expect(manager.get_by_role('status')).to_contain_text('Найдено ссылок')
            manager.get_by_role('button', name='История проверок ссылок').click()
            expect(manager.get_by_role('status')).to_have_text('Проверок в истории 2')
            manager.locator('summary').filter(has_text='недоступны 1').click()
            expect(manager.get_by_text(address, exact=False)).to_be_visible()
            browser.close()

    def test_batch_preview_publication_needs_confirmation_and_remembers_each_result(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            open_center = page.get_by_role('button', name='Центр сайтов', exact=True)
            open_center.click()
            center = page.get_by_role('dialog', name='Центр сайтов')
            center.get_by_label('Выбрать сайт Aviamasters', exact=True).check()
            center.get_by_label('Выбрать сайт Crash Miner', exact=True).check()
            center.get_by_role('button', name='Опубликовать выбранные сайты').click()
            form = page.get_by_role('dialog', name='Пакетная публикация Vercel')
            form.get_by_label('Project ID Vercel для Aviamasters').fill('prj_avia')
            form.get_by_label('Project ID Vercel для Crash Miner').fill('prj_crash')
            expect(form.get_by_label('Project ID Vercel для Falling Pickaxe')).to_have_count(0)
            with patch('publishing.api_request') as network:
                form.get_by_role('button', name='Составить план публикации').click()
                expect(form.get_by_role('status')).to_have_text('Проверьте проекты, ревизии и среду публикации.')
                form.locator('summary').filter(has_text='Проверки проекта Aviamasters').click()
                expect(form.get_by_text('Мобильные проверки', exact=False)).to_have_count(2)
                form.get_by_label('Vercel Access Token').fill('sample-token')
                send = form.get_by_role('button', name='Подтвердить и отправить пакет')
                expect(send).to_be_disabled()
                network.assert_not_called()
                network.side_effect = [
                    {'id': 'prj_avia', 'name': 'avia'}, {'id': 'prj_crash', 'name': 'crash'},
                    {'id': 'dpl_avia', 'readyState': 'READY', 'url': 'avia.vercel.app'},
                    {'id': 'dpl_crash', 'readyState': 'QUEUED', 'url': 'crash.vercel.app'},
                ]
                form.get_by_label('Подтверждаю публикацию указанных ревизий').check()
                send.click()
                expect(form.get_by_role('status')).to_have_text('Отправка пакета завершена')
                self.assertEqual([call.args[0] for call in network.call_args_list], ['GET', 'GET', 'POST', 'POST'])
            expect(form.get_by_role('link', name='Открыть деплой')).to_have_attribute('href', 'https://avia.vercel.app')
            form.get_by_role('button', name='Закрыть', exact=True).click()
            open_center.click()
            center.get_by_role('button', name='Пакеты публикации').click()
            expect(form.get_by_role('status')).to_have_text('Пакетов в истории 1')
            expect(form.get_by_label('Vercel Access Token')).to_have_value('')
            form.locator('summary').filter(has_text='Отправка пакета завершена').click()
            expect(form.get_by_text('QUEUED · dpl_crash')).to_be_visible()
            browser.close()

    def test_saved_deployment_revision_can_be_verified_and_history_reopened(self):
        import deployment_manifest
        import publishing

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            ident = next(row['id'] for row in server.store.list() if row['name'] == 'Aviamasters')
            site = server.store.get(ident)
            expected, = deployment_manifest.pages(site, markers=True)
            with server.store.connect() as db:
                publishing.record(db, site, dict(id='dpl_browser', status='READY',
                    url='https://preview.vercel.app'), 'prj_browser', '')

            def response(url, types, limit, *, time_limit, status_chain, same_origin):
                self.assertTrue(same_origin)
                status_chain.append(200)
                raw = f'<meta name="{deployment_manifest.META_NAME}" content="{expected["marker"]}">'
                return raw.encode(), url, 'utf-8'

            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            open_publish = page.get_by_role('button', name='Публикация Vercel', exact=True)
            open_publish.click()
            modal = page.get_by_role('dialog', name='Публикация Vercel')
            modal.get_by_text('Доступность страниц', exact=True).click()
            with patch('deployment_checks.fetch_resource', side_effect=response) as network:
                modal.get_by_role('button', name='Проверить доступность страниц').click()
                expect(modal.get_by_text('Ревизия подтверждена', exact=False)).to_be_visible()
                self.assertEqual(network.call_args.args[0], 'https://preview.vercel.app/')
            page.reload()
            expect(page.locator('#name')).to_have_text('Aviamasters')
            open_publish.click()
            modal.get_by_text('Доступность страниц', exact=True).click()
            modal.get_by_role('button', name='История проверок деплоя').click()
            expect(modal.get_by_text('Ревизия подтверждена', exact=False)).to_be_visible()
            browser.close()

    def test_opted_in_publication_checks_after_provider_reports_ready(self):
        from threading import Event

        import deployment_checks
        import deployment_manifest

        building = dict(id='dpl_automatic', status='BUILDING', url='')
        ready = dict(status='READY', url='https://preview.vercel.app')
        with (TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools,
              patch('publishing.publish', return_value=(building, 'prj_browser', '')),
              patch('publishing.refresh', return_value=ready)):
            ident = next(row['id'] for row in server.store.list() if row['name'] == 'Aviamasters')
            site = server.store.get(ident)
            expected, = deployment_manifest.pages(site, markers=True)
            finished = Event()
            finish = deployment_checks.complete

            def save_report(*arguments):
                finish(*arguments)
                finished.set()

            def response(url, *_args, status_chain, same_origin, **_kwargs):
                self.assertTrue(same_origin)
                status_chain.append(200)
                raw = f'<meta name="{deployment_manifest.META_NAME}" content="{expected["marker"]}">'
                return raw.encode(), url, 'utf-8'

            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}', wait_until='networkidle')
            open_publish = page.get_by_role('button', name='Публикация Vercel', exact=True)
            open_publish.click()
            modal = page.get_by_role('dialog', name='Публикация Vercel')
            modal.get_by_label('Project ID существующего проекта').fill('prj_browser')
            modal.get_by_label('Vercel Access Token').fill('sample-token')
            modal.get_by_label('Проверить доступность автоматически после публикации').check()
            with (patch('deployment_checks.fetch_resource', side_effect=response) as network,
                  patch('deployment_checks.complete', side_effect=save_report)):
                modal.get_by_role('button', name='Отправить в Vercel Preview').click()
                refresh = modal.get_by_role('button', name='Проверить статус', exact=True)
                expect(refresh).to_be_visible()
                network.assert_not_called()
                refresh.click()
                self.assertTrue(finished.wait(12))
                network.assert_called_once()
                self.assertEqual(network.call_args.args[0], 'https://preview.vercel.app/')
            page.reload(wait_until='networkidle')
            open_publish.click()
            expect(modal.get_by_label('Vercel Access Token')).to_have_value('')
            modal.get_by_text('Доступность страниц', exact=True).click()
            modal.get_by_role('button', name='История проверок деплоя').click()
            expect(modal.get_by_text('Автоматическая проверка завершена.')).to_be_visible()
            expect(modal.get_by_text('Ревизия подтверждена', exact=False)).to_be_visible()
            browser.close()

    def test_scheduled_publication_confirms_preview_then_sends_at_due_time(self):
        from threading import Event
        from time import time

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            now = [int(time())]
            server.scheduled_publisher.clock = lambda: now[0]
            finished = Event()
            finish = server.scheduled_publisher.finish

            def record(*args, **kwargs):
                finish(*args, **kwargs)
                finished.set()

            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 950})
            page.goto(f'http://127.0.0.1:{server.server_port}', wait_until='networkidle')
            open_publish = page.get_by_role('button', name='Публикация Vercel', exact=True)
            open_publish.click()
            modal = page.get_by_role('dialog', name='Публикация Vercel')
            modal.get_by_label('Project ID существующего проекта').fill('prj_schedule')
            modal.get_by_text('Расписание публикаций', exact=True).click()
            due = modal.get_by_label('Дата и время публикации').evaluate('input => Date.parse(input.value) / 1000')
            self.assertGreater(due, now[0])
            with (patch('publishing.verify_target', return_value='fixture') as verify,
                  patch('publishing.submit', return_value=dict(id='dpl_schedule', status='BUILDING', url='', mode='preview')) as submit,
                  patch.object(server.scheduled_publisher, 'finish', side_effect=record)):
                modal.get_by_role('button', name='Подготовить публикацию по расписанию').click()
                preview = modal.get_by_role('link', name='Открыть предпросмотр этой ревизии')
                expect(preview).to_have_attribute('href', re.compile(r'/preview/[a-f0-9]{32}\?version=1$'))
                expect(modal.get_by_text('Ожидает подтверждения', exact=True)).to_be_visible()
                verify.assert_not_called()
                modal.get_by_label('Vercel Access Token').fill('synthetic-schedule-token')
                modal.get_by_role('button', name='Подтвердить расписание').click()
                expect(modal.get_by_text('Запланировано', exact=True)).to_be_visible()
                submit.assert_not_called()
                now[0] = int(due)
                self.assertTrue(finished.wait(10))
                submit.assert_called_once()
            page.reload(wait_until='networkidle')
            open_publish.click()
            expect(modal.get_by_label('Vercel Access Token')).to_have_value('')
            modal.get_by_text('Расписание публикаций', exact=True).click()
            expect(modal.get_by_text('Принято площадкой', exact=True)).to_be_visible()
            expect(modal.get_by_text('dpl_schedule', exact=True)).to_be_visible()
            browser.close()

    def test_production_rollback_requires_confirmation_and_reopens_history(self):
        from test_vercel_rollbacks import DOMAIN, OLD, TOKEN, VercelEndpoint, job, save_deployment

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            avi = next(row for row in server.store.list() if row['name'] == 'Aviamasters')
            save_deployment(server.store, server.store.get(avi['id']))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            open_publish = page.get_by_role('button', name='Публикация Vercel', exact=True)
            open_publish.click()
            modal = page.get_by_role('dialog', name='Публикация Vercel')
            modal.get_by_label('Vercel Access Token').fill(TOKEN)
            modal.get_by_text('Откат Production', exact=True).click()
            endpoint = VercelEndpoint()
            with patch('publishing.api_request', side_effect=endpoint) as network:
                modal.get_by_role('button', name='Подготовить откат').click()
                expect(modal.get_by_text('Сейчас dpl_current · откат к dpl_old', exact=False)).to_be_visible()
                approve = modal.get_by_role('button', name='Отправить подтверждённый откат')
                expect(approve).to_be_disabled()
                modal.get_by_label('Введите домен Production для отката').fill(DOMAIN)
                expect(approve).to_be_disabled()
                self.assertTrue(all(call.args[0] == 'GET' for call in network.call_args_list))
                modal.get_by_label('Подтверждаю переключение Production').check()
                approve.click()
                expect(modal.get_by_role('button', name='Проверить статус отката')).to_be_visible()
                endpoint.active = OLD
                endpoint.last_job = job('succeeded')
                modal.get_by_role('button', name='Проверить статус отката').click()
                expect(modal.locator('summary').filter(has_text='Откат подтверждён')).to_be_visible()
                self.assertEqual(sum(call.args[0] == 'POST' for call in network.call_args_list), 1)
            page.reload()
            expect(page.locator('#name')).to_have_text('Aviamasters')
            open_publish.click()
            modal.get_by_text('История откатов Production', exact=True).click()
            modal.get_by_role('button', name='Показать сохранённые откаты').click()
            expect(modal.locator('summary').filter(has_text='Откат подтверждён')).to_be_visible()
            expect(modal.get_by_label('Vercel Access Token')).to_have_value('')
            browser.close()

    def test_connection_diagnostics_records_selected_results_and_displays_dashboard_scope(self):
        def github(target):
            self.assertEqual(target, 'github')
            return dict(target=target, http=403, state='restricted', milliseconds=8)

        with (TemporaryDirectory() as directory, patch('connection_diagnostics.probe_https', side_effect=github),
              browser_server(directory) as server, sync_playwright() as tools):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Aviamasters', exact=True).click()
            page.get_by_role('button', name='Диагностика подключений', exact=True).click()
            modal = page.get_by_role('dialog', name='Диагностика подключений')
            modal.get_by_label('Локальный MCP').uncheck()
            modal.get_by_label('GitHub API').check()
            modal.get_by_role('button', name='Проверить подключения').click()
            expect(modal.get_by_role('status')).to_have_text('Результаты подключения сохранены.')
            expect(modal.get_by_role('listitem')).to_contain_text('HTTPS доступен, требуется доступ к API · HTTP 403')
            modal.get_by_role('button', name='Закрыть').click()
            page.get_by_role('button', name='Сводка проектов', exact=True).click()
            dashboard = page.get_by_role('dialog', name='Сводка проектов')
            expect(dashboard.get_by_text('Aviamasters · GitHub API', exact=False)).to_be_visible()
            browser.close()

    def test_migration_flow_transfers_only_static_files_to_existing_pages_target(self):
        from test_github_pages import GithubPagesService, REPOSITORY, TARGET, TOKEN, demo_project

        remote = GithubPagesService()
        with (TemporaryDirectory() as directory, patch('github_api.request', side_effect=remote),
              browser_server(directory) as server, sync_playwright() as tools):
            server.store.create(dict(demo_project(), base='https://old.example.org'))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Example exported web', exact=True).click()
            page.get_by_role('button', name='Перенос сайта', exact=True).click()
            migration = page.get_by_role('dialog', name='Перенос сайта')
            migration.get_by_label('Временный HTTPS-адрес нового хостинга').fill(TARGET)
            migration.get_by_role('button', name='Подготовить пакет переноса').click()
            migration.get_by_role('button', name='Разместить пакет на GitHub Pages').click()
            pages = page.get_by_role('dialog', name='GitHub Pages')
            expect(pages.get_by_text('Адрес из пакета переноса', exact=False)).to_contain_text(TARGET.rstrip('/'))
            pages.get_by_label('Существующий репозиторий GitHub').fill(REPOSITORY)
            pages.get_by_label('Токен доступа GitHub').fill(TOKEN)
            pages.get_by_role('button', name='Подготовить публикацию GitHub Pages').click()
            expect(pages.get_by_text('Файлы из сохранённого пакета переноса.')).to_be_visible()
            pages.get_by_label('Подтвердите владелец/репозиторий').fill(REPOSITORY)
            pages.get_by_role('button', name='Отправить подтверждённый коммит').click()
            expect(pages.get_by_role('status')).to_have_text('Коммит создан')
            self.assertIn(b'https://old.example.org/', remote.files['docs/robots.txt'])
            self.assertNotIn('docs/backup/project.zip', remote.files)
            self.assertNotIn('docs/migration.json', remote.files)
            browser.close()

    def test_cloudflare_production_confirmed_publish_and_previous_release_rollback(self):
        from test_cloudflare import CREDENTIALS
        from test_cloudflare_production import CUSTOM_DOMAIN, OLDER, CloudflareProductionService
        from test_site_migration import migration_project

        remote = CloudflareProductionService()
        with (TemporaryDirectory() as directory, patch('cloudflare_pages.api', side_effect=remote),
              browser_server(directory) as server, sync_playwright() as tools):
            server.store.create(dict(migration_project(), base='https://' + CUSTOM_DOMAIN))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            project = page.get_by_role('button', name='Migration sample', exact=True)
            project.click()
            action = page.get_by_role('button', name='Cloudflare Pages', exact=True)
            action.click()
            modal = page.get_by_role('dialog', name='Cloudflare Pages')
            modal.get_by_label('Account ID').fill(CREDENTIALS['account'])
            modal.get_by_label('Имя проекта Pages').fill(CREDENTIALS['project'])
            token = modal.get_by_label('API Token с правом Pages Write')
            token.fill(CREDENTIALS['token'])
            expect(modal.get_by_label('Домен Cloudflare Production', exact=True)).to_have_value(CUSTOM_DOMAIN)
            modal.get_by_role('button', name='Подготовить Production', exact=True).click()
            confirmation = modal.get_by_label('Подтвердите домен Cloudflare Production')
            confirm = modal.get_by_role('button', name='Подтвердить изменение Production')
            expect(confirm).to_be_disabled()
            self.assertEqual(remote.changes, [])
            confirmation.fill(CUSTOM_DOMAIN)
            confirm.click()
            status = modal.get_by_role('status', name='', exact=True).first
            expect(status).to_have_text('Принято площадкой')
            modal.get_by_role('button', name='Сверить Production', exact=True).click()
            expect(status).to_have_text('Версия активна в Cloudflare Pages Production.')
            modal.get_by_role('button', name='Загрузить журнал сборки').click()
            expect(modal.get_by_text('2026-11-27T00:00:00Z Site deployed', exact=True)).to_be_visible()
            page.reload()
            project.click()
            action.click()
            expect(token).to_have_value('')
            token.fill(CREDENTIALS['token'])
            modal.get_by_role('button', name='Вернуть предыдущую версию Cloudflare').click()
            expect(modal.get_by_text('Целевой деплой · ' + OLDER, exact=True)).to_be_visible()
            confirmation.fill(CUSTOM_DOMAIN)
            confirm.click()
            modal.get_by_role('button', name='Сверить Production', exact=True).click()
            expect(status).to_have_text('Версия активна в Cloudflare Pages Production.')
            self.assertEqual(remote.changes[-1], ('rollback', OLDER))
            self.assertEqual(len(remote.changes), 2)
            browser.close()

    def test_sftp_publish_requires_confirmation_and_reopens_history(self):
        from test_sftp_publish import AUTH, CURRENT, MemorySftp, OPTIONS
        from test_site_migration import migration_project

        remote = MemorySftp()

        def public_page(origin, saved):
            self.assertEqual(origin, OPTIONS['url'].rstrip('/'))
            return dict(path=saved['path'], state='verified', chain=[200])

        with (TemporaryDirectory() as directory, patch('sftp_publish.connect', remote.connect),
              patch('sftp_publish.check_page', side_effect=public_page),
              browser_server(directory) as server, sync_playwright() as tools):
            server.store.create(migration_project())
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            project = page.get_by_role('button', name='Migration sample', exact=True)
            project.click()
            action = page.get_by_role('button', name='Публикация SFTP', exact=True)
            action.click()
            modal = page.get_by_role('dialog', name='Публикация SFTP')
            modal.get_by_label('Хост SFTP').fill(OPTIONS['host'])
            modal.get_by_label('Пользователь SSH').fill(OPTIONS['user'])
            modal.get_by_label('Каталог публикаций SFTP').fill(OPTIONS['root'])
            modal.get_by_label('Отпечаток ключа сервера SSH').fill(OPTIONS['fingerprint'])
            modal.get_by_label('Публичный HTTPS-адрес').fill(OPTIONS['url'])
            password = modal.get_by_label('Пароль SFTP или пароль ключа')
            password.fill(AUTH)
            modal.get_by_role('button', name='Подготовить публикацию SFTP').click()
            confirm = modal.get_by_role('button', name='Подтвердить переключение SFTP')
            expect(confirm).to_be_disabled()
            self.assertEqual(remote.events, [])
            modal.get_by_label('Введите назначение SFTP полностью').fill('test-deploy@vps.example.org:22 /srv/site')
            confirm.click()
            expect(modal.get_by_role('status')).to_have_text('Версия активна на сервере')
            self.assertNotEqual(remote.links[CURRENT], 'releases/initial')
            modal.get_by_role('button', name='Сверить HTTPS и страницы').click()
            expect(modal.get_by_role('listitem').filter(has_text='Совпадает с ревизией').first).to_be_visible()
            page.reload()
            project.click()
            action.click()
            expect(password).to_have_value('')
            modal.locator('summary').filter(has_text='Версия активна на сервере').click()
            expect(modal.get_by_role('button', name='Подготовить откат SFTP')).to_be_visible()
            expect(modal.get_by_role('listitem').filter(has_text='Совпадает с ревизией').first).to_be_visible()
            browser.close()

    def test_github_pages_upload_confirms_repository_and_checks_public_revision(self):
        from test_github_pages import GithubPagesService, REPOSITORY, TARGET, TOKEN, demo_project

        remote = GithubPagesService()

        def public_page(url, types, limit, status_chain, **options):
            self.assertTrue(url.startswith(TARGET))
            status_chain.append(200)
            return remote.files['docs/' + (url.removeprefix(TARGET) or 'index.html')], url, 'utf-8'

        with (TemporaryDirectory() as directory, patch('github_api.request', side_effect=remote),
              patch('deployment_checks.fetch_resource', side_effect=public_page),
              browser_server(directory) as server, sync_playwright() as tools):
            server.store.create(demo_project())
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Example exported web', exact=True).click()
            action = page.get_by_role('button', name='GitHub Pages', exact=True)
            action.click()
            modal = page.get_by_role('dialog', name='GitHub Pages')
            modal.get_by_label('Существующий репозиторий GitHub').fill(REPOSITORY)
            modal.get_by_label('Токен доступа GitHub').fill(TOKEN)
            modal.get_by_role('button', name='Подготовить публикацию GitHub Pages').click()
            confirm = modal.get_by_role('button', name='Отправить подтверждённый коммит')
            expect(confirm).to_be_disabled()
            modal.locator('summary').filter(has_text='Будут добавлены').click()
            expect(modal.get_by_text('docs/.nojekyll', exact=True)).to_be_visible()
            self.assertEqual(remote.updates, [])
            modal.get_by_label('Подтвердите владелец/репозиторий').fill(REPOSITORY)
            confirm.click()
            expect(modal.get_by_role('status')).to_have_text('Коммит создан')
            remote.builds = [dict(id=70, commit=remote.head, status='built')]
            modal.get_by_role('button', name='Проверить статус сборки').click()
            expect(modal.get_by_role('link', name='Открыть сайт Pages')).to_have_attribute('href', TARGET)
            modal.get_by_role('button', name='Сверить публичные страницы').click()
            expect(modal.get_by_role('listitem').filter(has_text='/example-web/guide.html')).to_contain_text(
                'Совпадает с ревизией')
            page.reload()
            page.get_by_role('button', name='Example exported web', exact=True).click()
            action.click()
            expect(modal.get_by_label('Токен доступа GitHub')).to_have_value('')
            modal.locator('summary').filter(has_text='Опубликовано').click()
            expect(modal.get_by_role('listitem').filter(has_text='/example-web/guide.html')).to_be_visible()
            self.assertEqual(len(remote.updates), 1)
            browser.close()

    def test_site_migration_downloads_saved_package_and_reopens_verification(self):
        from test_site_migration import TARGET, migration_project

        def page_check(origin, page):
            self.assertEqual(origin, TARGET)
            return dict(path=page['path'], state='verified', chain=[200])

        def document_check(origin, item):
            self.assertEqual(origin, TARGET)
            return dict(file=item[0], state='verified')

        with (TemporaryDirectory() as directory, patch('site_migration.check_page', side_effect=page_check),
              patch('site_migration.check_document', side_effect=document_check),
              browser_server(directory) as server, sync_playwright() as tools):
            server.store.create(migration_project())
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(accept_downloads=True, viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Migration sample', exact=True).click()
            open_migration = page.get_by_role('button', name='Перенос сайта', exact=True)
            open_migration.click()
            modal = page.get_by_role('dialog', name='Перенос сайта')
            modal.get_by_label('Временный HTTPS-адрес нового хостинга').fill(TARGET)
            modal.get_by_role('button', name='Подготовить пакет переноса').click()
            expect(modal.get_by_role('status')).to_have_text('Пакет переноса подготовлен.')
            with page.expect_download() as downloaded:
                modal.get_by_role('link', name='Скачать пакет переноса').click()
            with ZipFile(downloaded.value.path()) as package:
                self.assertIn('backup/project.zip', package.namelist())
                self.assertIn('site/guide.html', package.namelist())
                self.assertIn('CUTOVER.txt', package.namelist())
            modal.get_by_role('button', name='Проверить новое размещение и ссылки').click()
            expect(modal.get_by_text('Проверки размещения прошли', exact=False)).to_be_visible()
            expect(modal.get_by_text('HTTPS проверен')).to_be_visible()
            page.reload()
            page.get_by_role('button', name='Migration sample', exact=True).click()
            open_migration.click()
            expect(modal.get_by_text('Проверки размещения прошли', exact=False)).to_be_visible()
            browser.close()

    def test_domain_finder_generates_and_distinguishes_registrar_from_public_checks(self):
        from test_domain_archive import NAME, wayback
        from test_domain_finder import ACCOUNT, AVAILABLE, TAKEN, TOKEN

        def lookup(name):
            state = 'undisclosed' if name == TAKEN else 'not_found'
            document = dict(events=[]) if name == TAKEN else None
            return dict(status=state, source='https://rdap.example.org/domain/' + name, expiration=None), document

        reply = dict(domains=[dict(name=AVAILABLE, registrable=True,
            pricing=dict(currency='USD', registration_cost='9.25', renewal_cost='10.50'))])
        with (TemporaryDirectory() as directory, patch('domain_expiration.lookup', side_effect=lookup),
              patch('cloudflare_api.request', return_value=reply) as registrar,
              patch('domain_archive.fetch_resource', side_effect=wayback),
              browser_server(directory) as server, sync_playwright() as tools):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            control = page.get_by_role('button', name='Поиск домена', exact=True)
            control.click()
            modal = page.get_by_role('dialog', name='Поиск домена')
            modal.get_by_label('Название для вариантов').fill('SEO Hub')
            modal.get_by_role('button', name='Сформировать варианты').click()
            expect(modal.get_by_text('Вариантов: 9')).to_be_visible()
            names = modal.get_by_label('Доменные имена, по одному на строку')
            expect(names).to_have_value(re.compile(r'seo-hub\.com'))
            names.fill(TAKEN + '\n' + AVAILABLE)
            modal.get_by_role('button', name='Проверить RDAP и адреса площадок').click()
            result = modal.get_by_role('table', name='Результаты проверки доменов')
            expect(result.get_by_role('row', name=re.compile(TAKEN))).to_contain_text('Регистрация найдена в RDAP')
            expect(result.get_by_role('row', name=re.compile(AVAILABLE))).to_contain_text('Требуется ответ регистратора')
            registrar.assert_not_called()

            names.fill(AVAILABLE)
            modal.locator('summary').filter(has_text='Cloudflare Registrar').click()
            modal.get_by_label('Account ID регистратора').fill(ACCOUNT)
            modal.get_by_label('API Token Registrar Write').fill(TOKEN)
            modal.get_by_role('button', name='Проверить доступность у регистратора').click()
            expect(result.get_by_role('row', name=re.compile(AVAILABLE))).to_contain_text('Регистрация 9.25 USD')
            self.assertTrue(registrar.call_args.args[1].endswith('/registrar/domain-check'))
            modal.locator('summary').filter(has_text='История домена').click()
            modal.get_by_label('Домен для истории').fill(NAME)
            modal.get_by_role('button', name='Получить историю Wayback').click()
            expect(modal.get_by_text('Снимков: 1')).to_be_visible()
            modal.get_by_role('button', name='Изучить снимок').click()
            expect(modal.get_by_role('heading', name='Historical Gardening')).to_be_visible()
            expect(modal.get_by_text('seed.example (1)')).to_be_visible()
            expect(modal.get_by_role('link', name='Открыть снимок Wayback')).to_have_attribute(
                'href', re.compile('^https://web.archive.org/web/'))
            page.reload()
            control.click()
            modal.locator('summary').filter(has_text='Cloudflare Registrar').click()
            expect(modal.get_by_label('API Token Registrar Write')).to_have_value('')
            browser.close()

    def test_dns_checks_public_alias_and_confirms_cloudflare_change_with_downloadable_history(self):
        import json
        from test_dns import Cloudflare, INITIAL, OWNER, TOKEN, ZONE, ZONE_ID

        provider = Cloudflare()

        def public_dns(name, kind):
            self.assertEqual(name, OWNER)
            rows = [dict(name=name, type='CNAME', content='target.example.net', ttl=120)] if kind == 'CNAME' else []
            return dict(type=kind, state='ok', authenticated=False, records=rows)

        with (TemporaryDirectory() as directory, patch('dns_manager.api', side_effect=provider),
              patch('dns_diagnostics.public_query', side_effect=public_dns),
              browser_server(directory) as server, sync_playwright() as tools):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(accept_downloads=True, viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            control = page.get_by_role('button', name='DNS домена', exact=True)
            control.click()
            modal = page.get_by_role('dialog', name='DNS домена')
            modal.get_by_label('Имя для проверки').fill(OWNER)
            modal.get_by_label('Тип ожидаемой записи').select_option('CNAME')
            modal.get_by_label('Ожидаемый IP или CNAME').fill('target.example.net.')
            modal.get_by_role('button', name='Проверить публичный DNS').click()
            expect(modal.get_by_text('Ожидаемая запись найдена.', exact=False)).to_be_visible()
            expect(modal.get_by_role('table', name='Ответ для CNAME')).to_contain_text('target.example.net')

            modal.locator('summary').filter(has_text='Зона Cloudflare').click()
            modal.get_by_label('Имя зоны Cloudflare').fill(ZONE)
            modal.get_by_label('Zone ID Cloudflare').fill(ZONE_ID)
            modal.get_by_label('Имя записи в зоне').fill(OWNER)
            modal.get_by_label('API Token для DNS').fill(TOKEN)
            modal.get_by_role('button', name='Загрузить записи Cloudflare').click()
            expect(modal.get_by_role('table', name='Записи в зоне Cloudflare')).to_contain_text(INITIAL['content'])
            modal.get_by_label('Действие DNS').select_option('edit')
            modal.get_by_label('Значение записи').fill('192.0.2.42')
            modal.get_by_role('button', name='Подготовить изменение DNS').click()
            submit = modal.get_by_role('button', name='Применить изменение DNS')
            expect(submit).to_be_disabled()
            self.assertTrue(all(call[0] == 'GET' for call in provider.calls))
            expect(modal.get_by_role('table', name='Предыдущая запись')).to_contain_text(INITIAL['content'])
            modal.get_by_label('Подтверждаю изменение DNS для ' + OWNER).check()
            submit.click()
            expect(modal.get_by_role('status').filter(has_text='Cloudflare подтвердил изменение DNS.')).to_be_visible()
            self.assertEqual(provider.records[0]['content'], '192.0.2.42')

            page.reload()
            control.click()
            modal.locator('summary').filter(has_text='История изменений DNS').click()
            modal.locator('summary').filter(has_text='Применено').click()
            with page.expect_download() as saved:
                modal.get_by_role('button', name='Скачать снимок DNS').click()
            snapshot = json.loads(Path(saved.value.path()).read_bytes())
            self.assertEqual(snapshot['records'], [INITIAL])
            self.assertNotIn(TOKEN, json.dumps(snapshot))
            modal.locator('summary').filter(has_text='Зона Cloudflare').click()
            expect(modal.get_by_label('API Token для DNS')).to_have_value('')
            browser.close()

    def test_domain_registration_saves_rdap_date_and_configurable_reminders(self):
        from datetime import UTC, datetime, timedelta

        clock = datetime.now(UTC)
        report = dict(domain='example.org', status='verified', checked=clock.isoformat(),
                      expiration=(clock + timedelta(days=10)).isoformat(), source='https://rdap.example.org/domain/example.org')
        with (TemporaryDirectory() as directory, patch('domain_expiration.inspect', return_value=report) as lookup,
              browser_server(directory) as server, sync_playwright() as tools):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            control = page.get_by_role('button', name='Срок регистрации домена', exact=True)
            control.click()
            modal = page.get_by_role('dialog', name='Срок регистрации домена')
            modal.get_by_label('Имя зарегистрированного домена').fill('example.org')
            modal.get_by_role('button', name='Получить дату по RDAP').click()
            expect(modal.get_by_role('link', name='Ответ RDAP')).to_have_attribute('href', report['source'])
            expect(modal.get_by_text('Дата окончания · ', exact=False)).to_be_visible()
            modal.get_by_label('За 30 дней').uncheck()
            modal.get_by_label('За 14 дней').uncheck()
            modal.get_by_role('button', name='Сохранить напоминания').click()
            expect(modal.get_by_role('status')).to_have_text('Напоминания сохранены.')

            page.reload()
            reminders = page.get_by_role('button', name='Напоминаний о доменах: 1')
            control.click()
            expect(modal.get_by_label('За 30 дней')).not_to_be_checked()
            expect(modal.get_by_label('За 14 дней')).not_to_be_checked()
            expect(modal.get_by_label('За 7 дней')).to_be_checked()
            expect(reminders).to_have_count(0)
            modal.get_by_label('За 14 дней').check()
            modal.get_by_role('button', name='Сохранить напоминания').click()
            expect(modal.get_by_role('status')).to_have_text('Напоминания сохранены.')
            modal.get_by_role('button', name='Закрыть').click()
            reminders.click()
            notice = page.get_by_role('dialog', name='Напоминания о доменах')
            expect(notice.get_by_role('listitem')).to_contain_text('Aviamasters · example.org · Осталось 10 дн.')
            notice.get_by_role('button', name='Закрыть').click()
            page.get_by_role('button', name='Сводка проектов', exact=True).click()
            dashboard = page.get_by_role('dialog', name='Сводка проектов')
            expect(dashboard.get_by_role('heading', name='Окончание регистрации доменов')).to_be_visible()
            expect(dashboard.get_by_text('Aviamasters · example.org · Срок истекает', exact=False)).to_be_visible()
            lookup.assert_called_once_with('example.org')
            browser.close()

    def test_ssl_notification_survives_reload_and_clears_after_verification(self):
        from datetime import UTC, datetime, timedelta

        address = 'https://example.org/'
        failed = dict(host='example.org', state='hostname_mismatch', matches_host=False, expires=None)
        renewed = dict(host='example.org', state='valid', matches_host=True,
                       expires=(datetime.now(UTC) + timedelta(days=90)).isoformat())
        report = dict(requested=address, url=address, http=None, headers_ms=None, findings=[])
        observations = [dict(report, tls=[failed]), dict(report, http=200, tls=[renewed])]
        with (TemporaryDirectory() as directory, patch('site_health.capture', side_effect=observations),
              browser_server(directory) as server, sync_playwright() as tools):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            health = page.get_by_role('button', name='Проверить опубликованный URL')
            modal = page.get_by_role('dialog', name='Проверка опубликованного URL')
            notice = page.get_by_role('button', name='Уведомлений SSL: 1')

            health.click()
            modal.get_by_label('Публичный URL').fill(address)
            modal.get_by_role('button', name='Запустить проверку').click()
            expect(modal.get_by_text('example.org · Сертификат не соответствует домену', exact=True)).to_be_visible()
            modal.get_by_role('button', name='Закрыть').click()
            expect(notice).to_be_visible()

            page.reload()
            notice.click()
            notices = page.get_by_role('dialog', name='Уведомления SSL')
            expect(notices.get_by_role('listitem')).to_contain_text(
                'Aviamasters · example.org · Сертификат не соответствует домену · Последняя проверка')
            notices.get_by_role('button', name='Закрыть').click()
            health.click()
            modal.get_by_label('Публичный URL').fill(address)
            modal.get_by_role('button', name='Запустить проверку').click()
            expect(modal.get_by_text('example.org · Сертификат соответствует домену', exact=False)).to_be_visible()
            modal.get_by_role('button', name='Закрыть').click()
            expect(notice).to_have_count(0)
            browser.close()

    def test_automatic_site_check_reaches_shared_history_and_can_be_paused(self):
        from test_health_scheduler import REPORT, URL

        with TemporaryDirectory() as directory, patch('health_scheduler.CHECK_INTERVAL', 0.05), \
             patch('site_health.capture', return_value=REPORT) as network, browser_server(directory) as server, \
             sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            ident = next(row['id'] for row in server.store.list() if row['name'] == 'Aviamasters')
            open_health = page.get_by_role('button', name='Проверить опубликованный URL', exact=True)
            open_health.click()
            modal = page.get_by_role('dialog', name='Проверка опубликованного URL')
            modal.get_by_text('Расписание проверок', exact=True).click()
            expect(modal.get_by_text('Расписание пока не задано.')).to_be_visible()
            modal.get_by_label('URL для автоматической проверки').fill(URL)
            modal.get_by_label('Интервал проверки').select_option('15')
            modal.get_by_label('Проверять по расписанию').check()
            modal.get_by_role('button', name='Сохранить расписание').click()
            expect(modal.get_by_role('status')).to_have_text('Расписание сохранено.')
            page.wait_for_function("""id => fetch('/api/site-health/' + id)
                .then(response => response.json()).then(rows => rows.some(row => row.source === 'scheduled'))""",
                                   arg=ident, timeout=10000)
            modal.get_by_role('button', name='Обновить историю проверок').click()
            expect(modal.locator('summary').filter(has_text='По расписанию · HTTP 404')).to_be_visible()
            modal.get_by_role('button', name='Закрыть', exact=True).click()
            page.get_by_role('button', name='Сводка проектов', exact=True).click()
            dashboard = page.get_by_role('dialog', name='Сводка проектов')
            expect(dashboard.get_by_text('Aviamasters · ' + URL, exact=False)).to_be_visible()
            dashboard.get_by_role('button', name='Закрыть', exact=True).click()
            open_health.click()
            modal.get_by_text('Расписание проверок', exact=True).click()
            expect(modal.get_by_label('Проверять по расписанию')).to_be_checked()
            modal.get_by_label('Проверять по расписанию').uncheck()
            modal.get_by_role('button', name='Сохранить расписание').click()
            expect(modal.get_by_text('Расписание приостановлено.')).to_be_visible()
            network.assert_called_once_with(URL)
            browser.close()

    def test_code_editor_runs_js_only_in_sandbox_and_exports_static_fragment(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_label('Тип блока').select_option('custom_html')
            page.locator('#add').click()
            page.get_by_role('button', name='Редактор HTML, CSS и JS').click()
            lab = page.get_by_role('dialog', name='Редактор кода фрагмента')
            lab.get_by_label('HTML фрагмента').fill('<p id="sample">Static</p>')
            lab.get_by_role('button', name='CSS', exact=True).click()
            lab.get_by_label('CSS фрагмента').fill('#sample{color:rgb(115, 90, 45)}')
            lab.get_by_role('button', name='JavaScript', exact=True).click()
            js = lab.get_by_label('JavaScript фрагмента')
            js.fill('const broken =')
            lab.get_by_role('button', name='Проверить код').click()
            expect(lab.get_by_role('status')).to_have_text('Исправьте ошибки кода.')
            js.fill("""const node = document.getElementById('sample');
                try { parent.document.querySelector('title'); }
                catch { node.textContent = 'Editor protected'; }
                fetch('/api/library').then(() => { node.textContent = 'Network accessible'; })
                  .catch(() => { node.textContent += ' / network blocked'; });""")
            lab.get_by_role('button', name='Запустить предпросмотр').click()
            sandbox = lab.frame_locator('iframe')
            expect(sandbox.locator('#sample')).to_have_text('Editor protected / network blocked')
            expect(sandbox.locator('#sample')).to_have_css('color', 'rgb(115, 90, 45)')
            lab.get_by_role('button', name='Сохранить код').click()
            expect(lab.get_by_role('status')).to_have_text('Код сохранён в истории проекта.')
            lab.get_by_role('button', name='Закрыть', exact=True).click()
            fragment = page.frame_locator('#preview').frame_locator('.custom_html iframe')
            expect(fragment.locator('#sample')).to_have_text('Static')
            with page.expect_download() as downloaded:
                page.get_by_role('button', name='Экспорт ZIP', exact=True).click()
            with ZipFile(downloaded.value.path()) as archive:
                html = archive.read('index.html')
                self.assertIn(b'color:rgb(115, 90, 45)', html)
                self.assertNotIn(b'Network accessible', html)
            page.reload()
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.locator('#blocks').get_by_role('button', name='HTML-фрагмент', exact=False).click()
            page.get_by_role('button', name='Редактор HTML, CSS и JS').click()
            lab.get_by_role('button', name='JavaScript', exact=True).click()
            self.assertIn('network blocked', lab.get_by_label('JavaScript фрагмента').input_value())
            browser.close()

    def test_editor_undo_redo_and_clipboard_preserve_exported_block_order(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.route('**/api/library', lambda response: response.fulfill(status=503), times=1)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            undo = page.get_by_role('button', name='Отменить правку', exact=True)
            redo = page.get_by_role('button', name='Повторить правку', exact=True)
            expect(undo).to_be_disabled()
            page.get_by_label('Тип блока').select_option('text')
            blocks = page.locator('#blocks')
            count = blocks.locator('button').count()
            page.locator('#add').click()
            expect(blocks.locator('[aria-current="true"]')).to_have_text('⋮⋮ Текст · Текст')
            title = page.get_by_label('Заголовок блока', exact=True)
            title.fill('Clipboard Alpha')
            page.get_by_label('Текст', exact=True).fill('Copied body')
            page.get_by_role('button', name='Копировать блок', exact=True).click()
            paste = page.get_by_role('button', name='Вставить блок', exact=True)
            expect(paste).to_be_enabled()
            paste.press('Control+KeyV')
            expect(blocks.locator('button')).to_have_count(count + 2)
            expect(blocks.get_by_text('Clipboard Alpha', exact=False)).to_have_count(2)
            title.fill('Clipboard Beta')
            page.get_by_role('button', name='Переместить выше').click()
            changed = blocks.get_by_role('button').filter(has_text='Clipboard')
            expect(changed).to_have_text(['⋮⋮ Текст · Clipboard Beta', '⋮⋮ Текст · Clipboard Alpha'])
            undo.click()
            expect(changed).to_have_text(['⋮⋮ Текст · Clipboard Alpha', '⋮⋮ Текст · Clipboard Beta'])
            expect(title).to_have_value('Clipboard Beta')
            redo.press('Control+Shift+KeyZ')
            expect(changed).to_have_text(['⋮⋮ Текст · Clipboard Beta', '⋮⋮ Текст · Clipboard Alpha'])
            page.get_by_role('button', name='Сохранить', exact=True).click()
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            page.reload()
            expect(page.locator('#name')).to_have_text('Aviamasters')
            expect(changed).to_have_text(['⋮⋮ Текст · Clipboard Beta', '⋮⋮ Текст · Clipboard Alpha'])
            expect(undo).to_be_disabled()
            with page.expect_download() as downloaded:
                page.get_by_role('button', name='Экспорт ZIP', exact=True).click()
            with ZipFile(downloaded.value.path()) as archive:
                html = archive.read('index.html')
                self.assertLess(html.index(b'Clipboard Beta'), html.index(b'Clipboard Alpha'))
                self.assertEqual(html.count(b'Copied body'), 2)
            browser.close()

    def test_editor_can_undo_and_redo_creation_of_a_saved_page(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_role('button', name='Новая страница', exact=True).click()
            dialog = page.get_by_role('dialog', name='Новая страница')
            dialog.get_by_label('Название в меню').fill('Undo guide')
            dialog.get_by_label('Адрес без .html').fill('undo-guide')
            dialog.get_by_role('button', name='Создать', exact=True).click()
            pages = page.get_by_label('Страница', exact=True)
            expect(pages).to_have_value('undo-guide')
            page.get_by_role('button', name='Отменить правку', exact=True).click()
            expect(pages.locator('option[value="undo-guide"]')).to_have_count(0)
            expect(pages).to_have_value('')
            page.get_by_role('button', name='Повторить правку', exact=True).click()
            expect(pages).to_have_value('undo-guide')
            expect(page.frame_locator('#preview').get_by_role('heading', name='Undo guide', exact=True)).to_be_visible()
            browser.close()

    def test_editor_undo_keeps_revision_conflict_when_another_window_saved_first(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            title = page.get_by_label('Заголовок блока', exact=True)
            initial = title.input_value()
            title.fill('Local change')
            save = page.get_by_role('button', name='Сохранить', exact=True)
            save.click()
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            ident = next(row['id'] for row in server.store.list() if row['name'] == 'Aviamasters')
            current = server.store.get(ident)
            other = server.store.save(ident, dict(current, name='Saved in another window'), current['revision'])
            page.get_by_role('button', name='Отменить правку', exact=True).click()
            expect(title).to_have_value(initial)
            save.click()
            expect(page.locator('#status')).to_contain_text('Проект изменён в другом окне.')
            self.assertEqual(server.store.get(ident), other)
            browser.close()

    def test_revision_notes_and_bulk_styles_are_recoverable(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            before = {row['name']: server.store.get(row['id']) for row in server.store.list()}
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='История', exact=True).click()
            notes = page.get_by_role('dialog', name='История сохранений')
            notes.get_by_text('Комментарии к версии 1', exact=True).click()
            notes.get_by_label('Комментарий к версии 1', exact=True).fill('Before redesign')
            notes.get_by_role('button', name='Добавить комментарий').click()
            expect(notes.get_by_text('Before redesign', exact=True)).to_be_visible()
            notes.get_by_role('button', name='Закрыть', exact=True).click()

            page.get_by_role('button', name='Массовое оформление', exact=True).click()
            bulk = page.get_by_role('dialog', name='Массовое оформление')
            bulk.get_by_label('Crash Miner', exact=True).check()
            bulk.get_by_label('Обновить: Цвет акцента', exact=True).check()
            bulk.get_by_label('Цвет акцента', exact=True).fill('#112233')
            bulk.get_by_role('button', name='Предпросмотр обновления').click()
            expect(bulk.get_by_role('status')).to_have_text('Проектов с изменениями: 2')
            self.assertEqual(server.store.get(before['Crash Miner']['id']), before['Crash Miner'])
            bulk.get_by_role('button', name='Создать копии и применить').click()
            expect(bulk.get_by_role('status')).to_have_text('Обновлено проектов: 2')
            self.assertEqual(server.store.get(before['Falling Pickaxe']['id']), before['Falling Pickaxe'])
            with page.expect_download() as downloaded:
                bulk.get_by_role('link', name='Crash Miner', exact=False).click()
            with ZipFile(downloaded.value.path()) as archive:
                self.assertIn(before['Crash Miner']['accent'].encode(), archive.read('project.json'))
            bulk.get_by_role('button', name='Закрыть', exact=True).click()
            page.get_by_role('button', name='Журнал изменений', exact=True).click()
            journal = page.get_by_role('dialog', name='Журнал изменений')
            expect(journal.get_by_text('Массовое обновление оформления', exact=False)).to_be_visible()
            browser.close()

    def test_backlink_reports_show_new_and_unconfirmed_rows(self):
        from test_backlinks import FIRST, SECOND

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Обратные ссылки', exact=True).click()
            dialog = page.get_by_role('dialog', name='Обратные ссылки')
            dialog.get_by_label('Источник данных').fill('Manual export')
            dialog.get_by_label('Область выгрузки').fill('example.org')
            dialog.get_by_label('Полная выгрузка для этой области').check()
            dialog.get_by_label('Дата отчёта').fill('2026-10-01')
            file = dialog.get_by_label('CSV обратных ссылок')
            file.set_input_files({'name': 'first.csv', 'mimeType': 'text/csv', 'buffer': FIRST})
            dialog.get_by_role('button', name='Импортировать отчёт').click()
            expect(dialog.get_by_role('status')).to_have_text('Импортировано ссылок: 2')
            dialog.get_by_label('Полная выгрузка для этой области').uncheck()
            dialog.get_by_label('Дата отчёта').fill('2026-10-12')
            file.set_input_files({'name': 'second.csv', 'mimeType': 'text/csv', 'buffer': SECOND})
            dialog.get_by_role('button', name='Импортировать отчёт').click()
            expect(dialog.get_by_role('status')).to_have_text('Импортировано ссылок: 1')
            expect(dialog.get_by_text('Потеря не подтверждена: 2', exact=False)).to_be_visible()
            dialog.get_by_label('Статус ссылки', exact=True).select_option('new')
            expect(dialog.get_by_role('table').locator('tbody tr')).to_have_count(1)
            expect(dialog.get_by_role('table')).to_contain_text('https://new.example/b')
            with page.expect_download() as result:
                dialog.get_by_role('button', name='Скачать историю CSV').click()
            self.assertIn('unconfirmed', Path(result.value.path()).read_text(encoding='utf-8-sig'))
            browser.close()

    def test_link_library_preview_apply_and_reopen_history(self):
        from backup import read_backup
        from presets import block, project
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            sites = [server.store.create(project(name, '', '#102030', '#009977', [
                block('hero', name, button='Event', url='https://trip.example/old'),
                block('links', 'Links', 'Other|https://other.example/')])) for name in ('Valley', 'River')]
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.locator('#projects').get_by_role('button', name='Valley', exact=True).click()
            page.get_by_role('button', name='Менеджер ссылок', exact=True).click()
            manager = page.get_by_role('dialog', name='Менеджер ссылок')
            manager.get_by_role('button', name='Библиотека всех проектов').click()
            manager.get_by_label('Проект, страница, текст или адрес').fill('trip.example')
            manager.get_by_role('button', name='Искать по проектам').click()
            expect(manager).to_contain_text('Найдено ссылок · 2. Проектов · 2')
            for site in sites:
                manager.get_by_label(site['name'] + ' · index.html · Event').check()
            manager.get_by_label('Новый адрес для всех проектов').fill('https://next.example/#entry')
            manager.get_by_text('Метки UTM для нового адреса', exact=True).click()
            manager.get_by_label('utm_source', exact=True).fill('hike')
            manager.get_by_label('Партнёрская ссылка', exact=True).check()
            manager.get_by_label('Текст раскрытия на затронутых страницах').fill('Partner note')
            preview = manager.get_by_role('button', name='Показать план замены')
            apply = manager.get_by_role('button', name='Создать копии и заменить ссылки')
            preview.click()
            expect(apply).to_be_visible()
            expect(apply).to_be_disabled()
            manager.get_by_label('utm_source', exact=True).fill('outing')
            expect(apply).to_be_hidden()
            preview.click()
            result = 'https://next.example/?utm_source=outing#entry'
            expect(manager).to_contain_text('Новый адрес · ' + result)
            self.assertEqual(server.store.get(sites[0]['id']), sites[0])
            manager.get_by_label('Подтверждаю изменения во всех перечисленных проектах').check()
            apply.click()
            expect(manager.get_by_role('status')).to_have_text('Обновлено проектов · 2')
            with page.expect_download() as download:
                manager.get_by_role('link', name='Копия до замены · Valley').click()
            saved, _, _ = read_backup(Path(download.value.path()).read_bytes())
            self.assertEqual(saved['blocks'], sites[0]['blocks'])
            manager.get_by_label('Проект, страница, текст или адрес').fill('next.example')
            manager.get_by_role('combobox', name='Тип адреса').select_option('utm')
            expect(manager).to_contain_text('Найдено ссылок · 2. Проектов · 2')
            with page.expect_download() as download:
                manager.get_by_role('button', name='Выгрузить найденные ссылки · CSV').click()
            self.assertEqual(Path(download.value.path()).read_text('utf-8-sig').count(result), 2)
            for site in sites:
                saved = server.store.get(site['id'])
                self.assertEqual(saved['blocks'][0]['url'], result)
                self.assertEqual(saved['blocks'][-1]['body'], 'Partner note')
            manager.get_by_role('button', name='Ссылки проекта', exact=True).click()
            manager.get_by_role('button', name='История изменения адресов').click()
            expect(manager).to_contain_text('Было · Event — https://trip.example/old')
            page.reload()
            page.locator('#projects').get_by_role('button', name='River', exact=True).click()
            page.get_by_role('button', name='Менеджер ссылок', exact=True).click()
            manager.get_by_role('button', name='История изменения адресов').click()
            expect(manager).to_contain_text('Стало · Event — ' + result)
            browser.close()

    def test_continue_local_files_after_reopening_history(self):
        from presets import block, project
        from render import WEB
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            files = ['avia.webp', 'crash.webp', 'pickaxe.webp']
            size = max((WEB / 'assets' / name).stat().st_size for name in files)
            site = server.store.create(project('Large inventory', '', '#102030', '#009977', [
                block('hero', 'Gallery'), *[block('image', image=name) for name in files]]))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            manager = page.get_by_role('dialog', name='Менеджер ссылок')

            def enter():
                page.locator('#projects').get_by_role('button', name='Large inventory', exact=True).click()
                page.get_by_role('button', name='Менеджер ссылок', exact=True).click()
                expect(manager.get_by_role('status')).to_contain_text('Ссылок не найдено')

            with patch('resource_integrity.BATCH_LIMIT', size):
                enter()
                manager.get_by_role('button', name='Проверить ссылки проекта').click()
                more = manager.get_by_role('button', name='Продолжить проверку файлов')
                expect(more).to_be_visible()
                page.reload()
                enter()
                manager.get_by_role('button', name='История проверок ссылок').click()
                manager.locator('summary').filter(has_text='недоступны 0').click()
                more.click()
                if sum((WEB / 'assets' / name).stat().st_size for name in files) > 2 * size:
                    expect(manager).to_contain_text('обработано 2 из 3')
                    more.click()
                expect(manager).to_contain_text('обработано 3 из 3')
                expect(more).to_be_hidden()
                self.assertEqual(server.store.get(site['id']), site)
            browser.close()

    def test_link_manager_replaces_only_selected_addresses(self):
        from presets import block, project

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            site = server.store.create(project('Batch', '', '#202030', '#aaaaff', [
                block('hero', 'Batch'), block('links', 'Links',
                    'First|https://example.org/a\nSecond|https://example.org/b\nThird|https://example.org/c'),
            ]))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Batch', exact=True).click()
            page.get_by_role('button', name='Менеджер ссылок', exact=True).click()
            dialog = page.get_by_role('dialog', name='Менеджер ссылок')
            dialog.get_by_label('Выбрать ссылку Batch · First', exact=True).check()
            dialog.get_by_label('Выбрать ссылку Batch · Third', exact=True).check()
            dialog.get_by_label('Новый адрес выбранных ссылок').fill('https://example.net/')
            dialog.get_by_role('button', name='Заменить выбранные').click()
            expect(dialog.get_by_role('status')).to_have_text('Адресов обновлено: 2')
            refreshed = server.store.get(site['id'])
            self.assertEqual(refreshed['blocks'][-1]['body'],
                             'First|https://example.net/\nSecond|https://example.org/b\nThird|https://example.net/')
            browser.close()

    def test_serp_archive_preserves_manual_screenshot_and_results(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Снимки выдачи', exact=True).click()
            archive = page.get_by_role('dialog', name='Снимки выдачи')
            archive.get_by_label('Поисковый запрос', exact=True).fill('Website examples')
            archive.get_by_label('Регион поиска').fill('BR')
            archive.get_by_label('Код языка', exact=True).fill('pt-BR')
            archive.get_by_label('Устройство', exact=True).select_option('mobile')
            archive.get_by_label('Дата снимка').fill('2026-10-14')
            archive.get_by_label('Таблица результатов', exact=False).fill(
                '2 | https://example.org/guide | organic | Guide\n1 | https://ad.example.org | ad | Sponsored')
            png = b64decode(page.evaluate("""() => {
                const canvas = document.createElement('canvas');
                canvas.width = 20;
                canvas.height = 10;
                return canvas.toDataURL('image/png').split(',')[1];
            }"""))
            archive.get_by_label('Изображение снимка').set_input_files(
                {'name': 'manual.png', 'mimeType': 'image/png', 'buffer': png})
            archive.get_by_role('button', name='Сохранить снимок выдачи').click()
            expect(archive.get_by_role('status')).to_have_text('Снимок сохранён.')
            expect(archive.get_by_role('table')).to_contain_text('https://example.org/guide')
            expect(archive.get_by_text('Органические домены: example.org (1)')).to_be_visible()
            expect(archive.get_by_role('img')).to_have_js_property('naturalWidth', 20)
            archive.get_by_role('button', name='Закрыть', exact=True).click()
            page.get_by_role('button', name='Снимки выдачи', exact=True).click()
            with page.expect_download() as downloaded:
                archive.get_by_role('link', name='Скачать изображение').click()
            self.assertEqual(Path(downloaded.value.path()).read_bytes(), png)
            browser.close()

    def test_rank_history_from_manual_observations(self):
        from test_rank_tracker import snapshots

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_role('button', name='Позиции в поиске').click()
            report = page.get_by_role('dialog', name='Позиции в поиске')
            report.get_by_label('CSV со снимками выдачи').set_input_files({
                'name': 'positions.csv', 'mimeType': 'text/csv',
                'buffer': snapshots(('2026-10-01', 8, 'https://example.org/'),
                                    ('2026-10-02', None, ''),
                                    ('2026-10-03', 3, 'https://example.org/new')),
            })
            report.get_by_role('button', name='Импортировать наблюдения').click()
            expect(report.get_by_role('status')).to_have_text('Обработано наблюдений: 3')
            expect(report.get_by_label('Серия наблюдений').locator('option')).to_have_text(
                'test query · google · DE · de · смартфон · example.org · https://example.org/')
            expect(report.get_by_text('Текущая: 3', exact=False)).to_be_visible()
            expect(report.get_by_role('table')).to_contain_text('Исчезла · https://example.org/')
            expect(report.get_by_role('table')).to_contain_text('https://example.org/new')
            browser.close()

    def test_content_analysis_respects_project_selection_and_preserves_data(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_role('button', name='Дублировать', exact=True).click()
            expect(page.locator('#name')).to_have_text('Aviamasters — копия')
            page.get_by_role('button', name='Дубли контента').click()
            dialog = page.get_by_role('dialog', name='Дубли контента')
            dialog.get_by_label('Aviamasters', exact=True).check()
            dialog.get_by_role('button', name='Найти совпадения').click()
            expect(dialog.get_by_role('status')).to_contain_text('Проверено страниц: 2 · похожих пар: 1')
            expect(dialog.get_by_text('Совпадает основной текст', exact=False)).to_be_visible()
            dialog.get_by_role('button', name='Закрыть', exact=True).click()

            page.get_by_role('button', name='Обновление контента').click()
            dialog = page.get_by_role('dialog', name='Обновление контента')
            dialog.get_by_role('button', name='Проверить контент').click()
            expect(dialog.get_by_role('status')).to_contain_text('Рекомендаций по страницам:')
            expect(dialog.get_by_text('Нет действительной даты обновления.', exact=False)).to_be_visible()
            self.assertTrue(all(row['revision'] == 1 for row in server.store.list()))
            browser.close()

    def test_screenshots_compare_without_network_upload(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}', wait_until='networkidle')
            requests = []
            page.on('request', lambda request: requests.append(request.url))
            page.get_by_role('button', name='Сравнить снимки').click()
            comparison = page.get_by_role('dialog', name='Визуальное сравнение сайтов')

            for label, color in [('Исходный сайт', '#ff0000'), ('Реконструированный сайт', '#ffff00')]:
                png = page.evaluate("""(color) => {
                    const canvas = document.createElement('canvas');
                    canvas.width = canvas.height = 8;
                    const context = canvas.getContext('2d');
                    context.fillStyle = color;
                    context.fillRect(0, 0, 8, 8);
                    return canvas.toDataURL().split(',')[1];
                }""", color)
                comparison.get_by_label(label, exact=True).set_input_files({
                    'name': 'sample.png', 'mimeType': 'image/png', 'buffer': b64decode(png),
                })
            mode = comparison.get_by_label('Режим', exact=True)
            mode.select_option('difference')
            difference = comparison.get_by_role('img', name='Различия снимков')
            pixels = '(el) => Array.from(el.getContext("2d").getImageData(0, 0, 1, 1).data)'
            expect(difference).to_be_visible()
            self.assertEqual(difference.evaluate(pixels), [0, 255, 0, 255])
            with page.expect_download() as report:
                comparison.get_by_role('button', name='Скачать сравнение CSV').click()
            self.assertIn('8,8,64,64,100.000,64,85', report.value.path().read_text('utf-8-sig'))
            mode.select_option('overlay')
            comparison.get_by_label('Прозрачность верхнего снимка').fill('100')
            overlay = comparison.get_by_role('img', name='Наложение снимков')
            self.assertEqual(overlay.evaluate(pixels), [255, 255, 0, 255])
            profile = comparison.get_by_label('Профиль снимков')
            profile.select_option('390')
            expect(overlay).to_be_hidden()
            profile.select_option('1366')
            expect(overlay).to_be_visible()
            self.assertEqual(requests, [])
            browser.close()

    def test_import_preserves_preamble_overline_and_primary_action(self):
        sample = b"""<!doctype html><html lang="en"><style>
            body{margin:0}section{padding:24px}article{padding:12px}
            .label{color:#634612;font-size:14px;text-align:center}
            .cta{display:inline-block;min-height:50px;background:#663311;color:#ffffff;border-radius:18px}
            @media(max-width:599px){.label{font-size:12px}.cta{border-radius:5px}}
            </style><header>Journal</header><main style="display:flex;flex-direction:column">
            <article><h2 id="first">Before the banner</h2><p>Early content</p></article>
            <section><p class="label">Special issue</p><h1>Read the journal</h1><p>Summary</p>
            <a class="cta" href="#first">Read first</a></section>
            <article><h2>Closing remarks</h2></article></main></html>"""
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Импорт HTML').click()
            page.get_by_label('Локальный HTML-файл').set_input_files(
                {'name': 'journal.html', 'mimeType': 'text/html', 'buffer': sample})
            page.get_by_label('Измерить оформление в браузере').check()
            page.get_by_role('button', name='Импортировать файл').click()
            page.get_by_role('dialog', name='Результат импорта').get_by_role('button', name='Закрыть', exact=True).click()
            page.get_by_role('button', name='Смартфон', exact=True).click()
            frame = page.frame_locator('#preview')
            expect(frame.locator('h1,h2')).to_have_text(['Before the banner', 'Read the journal', 'Closing remarks'])
            expect(frame.locator('header strong')).to_have_text('Journal')
            expect(frame.locator('.hero .cta')).to_have_text('Read first')
            label = frame.locator('.hero-overline')
            expect(label).to_have_text('Special issue')
            expect(label).to_have_css('font-size', '12px')
            mode = page.get_by_role('button', name='Править в предпросмотре')
            mode.click()
            label.click()
            edit = frame.get_by_label('Надзаголовок в предпросмотре')
            edit.fill('Updated <issue>')
            edit.press('Enter')
            expect(page.get_by_label('Текст над заголовком')).to_have_value('Updated <issue>')
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            mode.click()
            page.get_by_role('button', name='Адаптивность', exact=True).click()
            page.get_by_text('Оформление блока', exact=True).click()
            page.get_by_text('Надзаголовок и кнопка', exact=True).click()
            page.get_by_label('Фон кнопки баннера', exact=True).fill('#264869')
            page.get_by_label('Скрыть надзаголовок').check()
            expect(label).to_be_hidden()
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            page.reload()
            page.locator('#projects').get_by_role('button', name='Read the journal', exact=True).click()
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            exported = open_exported_page(browser, download.value.path(), 390)
            expect(exported.locator('.hero-overline')).to_be_hidden()
            button = exported.locator('.hero .cta')
            expect(button).to_have_css('background-color', 'rgb(38, 72, 105)')
            expect(button).to_have_css('border-radius', '5px')
            expect(button).to_have_attribute('href', '#' + exported.locator('h2').first.get_attribute('id'))
            exported.set_viewport_size({'width': 1366, 'height': 900})
            expect(exported.locator('.hero-overline')).to_have_text('Updated <issue>')
            expect(exported.locator('.hero-overline')).to_be_visible()
            expect(exported.locator('issue')).to_have_count(0)
            expect(button).to_have_css('border-radius', '18px')
            expect(button).to_have_css('background-color', 'rgb(102, 51, 17)')
            browser.close()

    def test_header_tagline_and_button_geometry_after_export(self):
        sample = b"""<html><head><style>
            body{margin:0} header{height:72px;display:flex;align-items:center;padding-inline:20px}
            .brand{font-size:22px;font-weight:800;color:#354b5c}
            small{display:block;font-size:12px;margin-top:5px;color:#576458}
            section{padding:30px 0 30px 10%}h1,p{width:50vw;margin:0}
            .cta{display:block;background:#163240;margin-top:20px;width:150px;height:52px}
            @media(max-width:599px){header nav{display:none} h1,p,.cta{width:80vw}small{font-size:11px}}
            </style></head><body><header><a class="brand" href="/">GreenWay<small>Walks and parks</small></a>
            <nav><a href="#map">Trails</a></nav></header><section><h1>City routes</h1><p>Plan a day trip</p>
            <a class="cta" href="#map">Route map</a></section><h2 id="map">Map</h2></body></html>"""
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Импорт HTML').click()
            page.get_by_label('Локальный HTML-файл').set_input_files(
                {'name': 'walks.html', 'mimeType': 'text/html', 'buffer': sample})
            page.get_by_label('Измерить оформление в браузере').check()
            page.get_by_role('button', name='Импортировать файл').click()
            page.get_by_role('dialog', name='Результат импорта').get_by_role('button', name='Закрыть', exact=True).click()
            page.get_by_role('button', name='Смартфон', exact=True).click()
            frame = page.frame_locator('#preview')
            expect(frame.locator('header strong')).to_have_text('GreenWay')
            expect(frame.locator('header nav')).to_be_hidden()
            subtitle = frame.locator('header small')
            expect(subtitle).to_have_text('Walks and parks')
            expect(subtitle).to_have_css('font-size', '11px')
            mode = page.get_by_role('button', name='Править в предпросмотре')
            mode.click()
            subtitle.click()
            control = frame.get_by_label('Подпись шапки в предпросмотре')
            control.fill('New <routes>')
            control.press('Enter')
            expect(page.get_by_label('Подпись под названием')).to_have_value('New <routes>')
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            mode.click()
            page.get_by_role('button', name='Адаптивность', exact=True).click()
            page.get_by_text('Оформление блока', exact=True).click()
            page.get_by_text('Название и подпись в шапке', exact=True).click()
            page.get_by_label('Размер подписи, px').fill('15')
            expect(subtitle).to_have_css('font-size', '15px')
            expect(page.locator('#status')).to_have_text('✓ Сохранено')
            page.reload()
            page.locator('#projects').get_by_role('button', name='City routes', exact=True).click()
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            exported = open_exported_page(browser, download.value.path(), 390)
            label = exported.locator('header small')
            expect(label).to_have_text('New <routes>')
            expect(label).to_have_css('font-size', '15px')
            expect(exported.locator('routes')).to_have_count(0)
            expect(exported.locator('header nav')).to_be_hidden()
            cta = exported.locator('.hero .cta')
            self.assertAlmostEqual(cta.bounding_box()['width'], exported.locator('.hero p').bounding_box()['width'], delta=1)
            exported.set_viewport_size({'width': 1366, 'height': 900})
            expect(label).to_have_css('font-size', '12px')
            expect(exported.locator('header nav')).to_be_visible()
            expect(cta).to_have_css('width', '150px')
            lead = exported.locator('.hero p').bounding_box()
            self.assertAlmostEqual(lead['x'], 136.6, delta=1)
            self.assertAlmostEqual(lead['width'], 683, delta=1)
            self.assertAlmostEqual(cta.bounding_box()['y'] - lead['y'] - lead['height'], 20, delta=1)
            browser.close()

    def test_shared_media_lookup_and_project_csv(self):
        import csv
        from io import StringIO

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            base = next(row for row in server.store.list() if row['name'] == 'Aviamasters')
            source = server.store.get(base['id'])
            server.store.create(dict(source, name='Copy <marker>', organization={'archived': True}))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 900}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.locator('#projects').get_by_role('button', name='Aviamasters', exact=True).click()
            page.get_by_role('button', name='Медиатека', exact=True).click()
            modal = page.get_by_role('dialog', name='Медиатека')
            scope = modal.get_by_role('combobox', name='Показать', exact=True)
            scope.select_option('exclusive')
            expect(modal).to_contain_text('Файлы не найдены.')
            scope.select_option('shared')
            card = modal.locator('.media-card')
            expect(card).to_have_count(1)
            card.get_by_role('button', name='Где используется').click()
            expect(card).to_contain_text('Сохранённых проектов — 2')
            expect(card).to_contain_text('Copy <marker> · версия 1 · архив')
            expect(card).to_contain_text('index.html · блок 2')
            expect(card.locator('marker')).to_have_count(0)
            with page.expect_download() as downloaded:
                modal.get_by_role('link', name='Файлы проекта и права · CSV').click()
            rows = list(csv.DictReader(StringIO(downloaded.value.path().read_text('utf-8-sig'))))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['Проект'], 'Aviamasters')
            self.assertEqual(rows[0]['Используется в проектах'], '2')
            card.get_by_role('button', name='Скрыть список').click()
            expect(card).not_to_contain_text('Copy <marker>')
            browser.close()

    def test_restore_damaged_asset_from_link_report(self):
        from presets import block, project
        from render import WEB
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            raw = (WEB / 'assets/avia.webp').read_bytes()
            name = sha256(raw).hexdigest() + '.webp'
            target = server.store.assets / name
            target.write_bytes(b'damaged')
            saved = server.store.create(project('Repair preview', '', '#233456', '#ffeedd',
                                                [block('hero', 'Title', image=name)]))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.locator('#projects').get_by_role('button', name='Repair preview', exact=True).click()
            page.get_by_role('button', name='Менеджер ссылок', exact=True).click()
            manager = page.get_by_role('dialog', name='Менеджер ссылок')
            check = manager.get_by_role('button', name='Проверить ссылки проекта')
            check.click()
            expect(manager).to_contain_text('Контрольная сумма SHA-256 не совпадает')
            manager.get_by_text('Восстановить из файла', exact=True).click()
            picker = manager.get_by_label('Исходный файл ' + name)
            confirm = manager.get_by_label('Подтверждаю восстановление для всех проектов с этим файлом')
            apply = manager.get_by_role('button', name='Восстановить оригинал')
            picker.set_input_files({'name': 'wrong.webp', 'mimeType': 'image/webp', 'buffer': b'wrong'})
            expect(apply).to_be_disabled()
            confirm.check()
            apply.click()
            expect(manager).to_contain_text('Выберите исходный файл без изменений')
            self.assertEqual(target.read_bytes(), b'damaged')
            picker.set_input_files({'name': 'original.webp', 'mimeType': 'image/webp', 'buffer': raw})
            expect(confirm).not_to_be_checked()
            confirm.check()
            apply.click()
            expect(manager).to_contain_text('Файл восстановлен.')
            self.assertEqual(target.read_bytes(), raw)
            check.click()
            expect(manager).to_contain_text('недоступны 0')
            self.assertEqual(server.store.get(saved['id']), saved)
            page.reload()
            page.locator('#projects').get_by_role('button', name='Repair preview', exact=True).click()
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            with ZipFile(download.value.path()) as site:
                self.assertEqual(site.read('assets/' + name), raw)
            browser.close()

    def test_import_measured_banner_and_edit_profiles_before_export(self):
        markup = b"""<html lang="en"><head><title>Layout test</title>
        <meta name="description" content="Metadata only"><style>
        body{margin:0;color:#101010} header{height:60px;background:#234;color:white}
        section{display:grid;grid-template-columns:60% 40%;min-height:480px;background:#fefefe}
        h1{font:900 36px/1.1 serif;text-align:center;color:#123456}
        p{font:400 18px/1.5 sans-serif;text-align:left;color:#314159}
        figure{margin:0;background:linear-gradient(110deg,#205753,#103537)}
        @media(max-width:599px){section{grid-template-columns:100%;grid-template-rows:1fr 222px}}
        @media(min-width:600px) and (max-width:1023px){figure{display:none}
        section{display:block;background:linear-gradient(#fff,#eee 62%,#ccc)}}
        </style></head><body><header>News</header><section><div class="hero-intro">
        <h1>First Story</h1><p>Real introduction.</p></div><figure></figure></section></body></html>"""
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1512, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Импорт HTML').click()
            page.get_by_label('Локальный HTML-файл').set_input_files(
                {'name': 'layout.html', 'mimeType': 'text/html', 'buffer': markup})
            page.get_by_label('Измерить оформление в браузере').check()
            page.get_by_role('button', name='Импортировать файл').click()
            result = page.get_by_role('dialog', name='Результат импорта')
            result.get_by_role('button', name='Закрыть', exact=True).click()
            page.locator('#blocks button').nth(1).click()
            page.get_by_role('button', name='Смартфон', exact=True).click()
            page.get_by_role('button', name='Адаптивность', exact=True).click()
            page.get_by_text('Оформление блока', exact=True).click()
            page.get_by_text('Оформление заголовка', exact=True).click()
            page.get_by_label('Цвет заголовка', exact=True).fill('#332288')
            page.get_by_text('Цветная область баннера', exact=True).click()
            expect(page.get_by_label('Положение области')).to_have_value('bottom')
            height = page.get_by_label('Высота сверху или снизу, px')
            expect(height).to_have_value('222')
            height.fill('190')
            frame = page.frame_locator('#preview')
            expect(frame.locator('.hero h1')).to_have_css('color', 'rgb(51, 34, 136)')
            page.get_by_role('button', name='Фон', exact=True).click()
            page.get_by_label('Устройство фона').select_option('tablet')
            middle = page.get_by_label('Позиция промежуточного цвета, %')
            expect(middle).to_have_value('62')
            middle.fill('55')
            page.get_by_role('button', name='Сохранить', exact=True).click()
            expect(page.locator('#status')).to_contain_text('Сохранено')
            page.reload()
            page.locator('#projects').get_by_role('button', name='First Story', exact=True).click()
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            exported = open_exported_page(browser, download.value.path(), 390)
            hero = exported.locator('.hero')
            expect(exported.locator('header')).to_have_css('background-color', 'rgb(34, 51, 68)')
            expect(hero.locator('p')).to_have_text('Real introduction.')
            expect(hero.locator('p')).to_have_css('color', 'rgb(49, 65, 89)')
            expect(hero.locator('h1')).to_have_css('color', 'rgb(51, 34, 136)')
            expect(hero.locator('h1')).to_have_css('font-weight', '900')
            expect(hero.locator('h1')).to_have_css('text-align', 'center')
            self.assertIn('190px', hero.evaluate('e=>getComputedStyle(e).gridTemplateRows'))
            self.assertIn('110deg', hero.evaluate('e=>getComputedStyle(e,"::before").backgroundImage'))
            exported.set_viewport_size({'width': 768, 'height': 1024})
            expect(hero).not_to_have_css('display', 'grid')
            layer = hero.locator('[data-bg-device="tablet"]')
            self.assertIn('55%', layer.evaluate('e=>getComputedStyle(e).backgroundImage'))
            exported.set_viewport_size({'width': 1366, 'height': 900})
            expect(hero.locator('h1')).to_have_css('color', 'rgb(18, 52, 86)')
            expect(hero).to_have_css('grid-template-areas', '"copy art"')
            self.assertAlmostEqual(hero.locator('.wrap').bounding_box()['width'], 1366 * .6 - 36, delta=2)
            self.assertFalse(exported.evaluate('document.body.scrollWidth > window.innerWidth'))
            browser.close()

    def test_import_fragment_with_implicit_body_restores_browser_canvas(self):
        from import_capture import prepare_capture
        from import_measurements import collect
        from storage import Store

        with TemporaryDirectory() as directory:
            store = Store(directory)
            html = ('<style>body{color:color(srgb 0.12549 0.188235 0.25098)}@media(max-width:599px){html{background:#ededed}}'
                    '</style><h1>Implicit body</h1><p>Text on the browser canvas.</p>')
            capture = prepare_capture({}, store.assets, html, '', {})
            project, _ = capture.prepare_project(store.assets, collect(capture))
            saved = store.create(project)
            reopened = store.get(saved['id'])
            self.assertEqual(reopened['background'], '#ffffff')
            self.assertEqual(reopened['theme_style']['text_color'], '#203040')
            self.assertEqual(reopened['theme_style']['device_colors'], {'mobile': {'background_color': '#ededed'}})

    def test_import_root_and_translucent_body_colors_survive_export(self):
        markup = b"""<html lang="en"><head><style>
            html{background:#e0e0e0} body{color:#202020}
            @media(max-width:599px){html{background:#000}body{background:rgba(255,255,255,.5);color:#000}}
            @media(min-width:600px) and (max-width:1023px){html{background:#123456}body{color:#fff}}
            </style></head><body><h1>Palette test</h1><p>Same project, three palettes.</p></body></html>"""
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Импорт HTML').click()
            page.get_by_label('Локальный HTML-файл').set_input_files(
                {'name': 'palette.html', 'mimeType': 'text/html', 'buffer': markup})
            page.get_by_label('Измерить оформление в браузере').check()
            page.get_by_role('button', name='Импортировать файл').click()
            result = page.get_by_role('dialog', name='Результат импорта')
            result.get_by_role('button', name='Закрыть', exact=True).click()
            page.reload()
            page.locator('#projects').get_by_role('button', name='Palette test', exact=True).click()
            with page.expect_download() as download:
                page.get_by_role('button', name='Экспорт ZIP').click()
            exported = open_exported_page(browser, download.value.path(), 390)
            for width, background, foreground in [
                (390, 'rgb(128, 128, 128)', 'rgb(0, 0, 0)'), (599, 'rgb(128, 128, 128)', 'rgb(0, 0, 0)'),
                (600, 'rgb(18, 52, 86)', 'rgb(255, 255, 255)'), (1023, 'rgb(18, 52, 86)', 'rgb(255, 255, 255)'),
                (1024, 'rgb(224, 224, 224)', 'rgb(32, 32, 32)')]:
                exported.set_viewport_size({'width': width, 'height': 900})
                expect(exported.locator('body')).to_have_css('background-color', background)
                expect(exported.locator('body')).to_have_css('color', foreground)
            browser.close()

    def test_imported_html_pngs_feed_overlay_difference_and_download_on_three_profiles(self):
        from PIL import Image

        html = b'''<html lang="en"><style>
        body { background:#aaccee; color:#102030; }
        @media (max-width:599px) { body { background:#99bbdd; } }
        h1 { font-size:28px; }
        </style><body><h1>Captured document</h1><p>Local capture sample.</p></body></html>'''
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            executable = os.environ.get('STUDIO_CHROMIUM')
            worker = os.environ.get('STUDIO_CAPTURE_CHROMIUM') or executable or tools.chromium.executable_path
            browser = tools.chromium.launch(executable_path=executable)
            with patch.dict(os.environ, STUDIO_CAPTURE_CHROMIUM=worker), patch('importer.fetch_resource') as network:
                page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
                origin = f'http://127.0.0.1:{server.server_port}'
                page.goto(origin, wait_until='networkidle')
                page.get_by_role('button', name='Импорт HTML').click()
                page.get_by_label('Локальный HTML-файл').set_input_files(
                    {'name': 'capture.html', 'mimeType': 'text/html', 'buffer': html})
                page.get_by_label('Измерить оформление в браузере').check()
                page.get_by_role('button', name='Импортировать файл').click()
                result = page.get_by_role('dialog', name='Результат импорта')
                result.get_by_role('button', name='Сравнить с исходным макетом').click()
                live = page.get_by_role('dialog', name='Сравнение после импорта')
                live.get_by_label('Профиль', exact=True).select_option('390')
                images = page.get_by_role('dialog', name='PNG-снимки после импорта')
                for width, height in ((390, 844), (768, 1024), (1366, 900)):
                    with page.expect_response('**/api/import-capture/screenshots', timeout=45000) as captured:
                        if width == 390:
                            live.get_by_role('button', name='Снять PNG для сравнения').click()
                        else:
                            images.get_by_label('Профиль снимков').select_option(str(width))
                            images.get_by_role('button', name='Снять PNG выбранного профиля').click()
                    if not captured.value.ok:
                        self.fail(f'Chromium capture on {width}px: {captured.value.json()["error"]}')
                    source = images.get_by_role('img', name='Снимок — Исходный сайт')
                    rebuilt = images.get_by_role('img', name='Снимок — Реконструированный сайт')
                    for canvas in (source, rebuilt):
                        expect(canvas).to_be_visible()
                        expect(canvas).to_have_js_property('width', width)
                        expect(canvas).to_have_js_property('height', height)
                    expected_background = [153, 187, 221, 255] if width == 390 else [170, 204, 238, 255]
                    color = source.evaluate('(canvas) => Array.from(canvas.getContext("2d").getImageData(1, 1, 1, 1).data)')
                    self.assertEqual(color, expected_background)
                mode = images.get_by_label('Режим', exact=True)
                mode.select_option('overlay')
                expect(images.get_by_role('img', name='Наложение снимков')).to_be_visible()
                mode.select_option('difference')
                expect(images.get_by_role('img', name='Различия снимков')).to_be_visible()
                expect(images.get_by_role('status')).to_contain_text('пикселей.')
                images.get_by_role('button', name='Снять все профили').click()
                expect(images.get_by_role('status')).to_contain_text('Готово профилей: 3', timeout=90000)
                with page.expect_download() as report:
                    images.get_by_role('button', name='Скачать сравнение CSV').click()
                lines = report.value.path().read_text('utf-8-sig').splitlines()
                self.assertEqual([line.split(',')[1] for line in lines[1:]], ['1366', '768', '390'])
                mode.select_option('side')
                with page.expect_download() as download:
                    images.get_by_role('button', name='Скачать снимок · Реконструированный сайт').click()
                self.assertEqual(download.value.suggested_filename, 'studio-project-1366.png')
                with Image.open(download.value.path()) as png:
                    self.assertEqual((png.format, png.size), ('PNG', (1366, 900)))
                network.assert_not_called()
            browser.close()

    def test_embedded_png_contains_registered_project_media_without_navigation(self):
        from io import BytesIO
        from PIL import Image

        from import_capture import CAPTURE_POLICY
        from presets import block, project
        from site_screenshots import take_pair

        worker = os.environ.get('STUDIO_CAPTURE_CHROMIUM') or os.environ.get('STUDIO_CHROMIUM')
        if not worker:
            with sync_playwright() as tools:
                browser = tools.chromium.launch()
                worker = tools.chromium.executable_path
                browser.close()
        with TemporaryDirectory() as directory:
            color = (238, 44, 171)
            image = BytesIO()
            Image.new('RGB', (140, 140), color).save(image, 'PNG')
            raw = image.getvalue()
            name = sha256(raw).hexdigest() + '.png'
            assets = Path(directory)
            (assets / name).write_bytes(raw)
            site = project('Embedded preview', '', '#151515', '#aaff77', [block('hero', 'Fixture', image=name)])
            source = ('<!doctype html><!--' + 'Текст ' * 24000 +
                      '--><style>body{background:#aaccee}</style><h1>Source fixture</h1>').encode()
            with (patch.dict(os.environ, STUDIO_CAPTURE_CHROMIUM=worker),
                  patch('site_screenshots.embedded_capture', return_value=True),
                  patch('site_screenshots.snapshot_origin', side_effect=AssertionError('Unexpected local navigation'))):
                shots = take_pair(source, CAPTURE_POLICY, site, assets, 390)
            with Image.open(BytesIO(b64decode(shots['original']))) as original:
                self.assertEqual(original.convert('RGB').getpixel((1, 1)), (170, 204, 238))
            with Image.open(BytesIO(b64decode(shots['original']))) as original:
                self.assertEqual(original.convert('RGB').getpixel((380, 800)), (170, 204, 238))
            with Image.open(BytesIO(b64decode(shots['reconstructed']))) as output:
                colors = {value: count for count, value in output.convert('RGB').getcolors(390 * 844)}
                self.assertGreater(colors.get(color, 0), 1000)

    def test_responsive_order_updates_dom_and_keyboard_order(self):
        from presets import block, project

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            first = block('button', 'First section', button='First action', url='https://example.org/first')
            second = block('button', 'Second section', button='Second action', url='https://example.org/second')
            second['layout'] = {'mobile': {'order': 1}}
            site = project('Order test', '', '#112233', '#6644aa',
                           [block('hero', 'Hero'), first, second, block('footer', 'Footer')])
            saved = server.store.create(site)
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 390, 'height': 800})
            origin = f'http://127.0.0.1:{server.server_port}'
            page.goto(f'{origin}/preview/{saved["id"]}')
            expect(page.locator('body > section h2')).to_have_text(['Second section', 'First section'])
            page.keyboard.press('Tab')
            expect(page.get_by_role('link', name='Second action')).to_be_focused()
            page.keyboard.press('Tab')
            expect(page.get_by_role('link', name='First action')).to_be_focused()
            page.set_viewport_size({'width': 1366, 'height': 800})
            expect(page.locator('body > section h2')).to_have_text(['First section', 'Second section'])
            expect(page.get_by_role('link', name='First action')).to_be_focused()
            expect(page.locator('body > :first-child')).to_have_class('hero')
            expect(page.locator('body > :last-child')).to_have_text('Footer')

            editor = browser.new_page(viewport={'width': 1366, 'height': 900})
            editor.goto(origin, wait_until='networkidle')
            editor.get_by_role('button', name='Order test', exact=True).click()
            editor.get_by_role('button', name='Смартфон', exact=True).click()
            expect(editor.frame_locator('#preview').locator('body > section h2')).to_have_text(
                ['Second section', 'First section'])
            browser.close()


    def test_export_respects_asymmetric_safe_areas_and_keeps_navigation_clear(self):
        from presets import block, project
        from render import export

        header = block('sticky_header', 'Sticky brand')
        action = block('mobile_cta', button='Contact workshop', url='https://example.org/')
        sections = [block('text', f'Section {i}', 'Editable content') for i in range(10)]
        footer = block('footer', 'Legal information', button='Read terms', url='https://example.org/terms')
        site = project('Safe area test', '', '#112233', '#6644aa', [header, *sections, action, footer])
        site['lang'] = 'ar'
        with TemporaryDirectory() as directory, sync_playwright() as tools:
            archive = Path(directory) / 'site.zip'
            archive.write_bytes(export(site, Path(directory)))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = open_exported_page(browser, archive, 390, has_touch=True, is_mobile=True)
            expect(page.locator('meta[name=viewport]')).to_have_attribute('content', re.compile('viewport-fit=cover'))
            page.add_style_tag(content=':root{--site-safe-left:38px;--site-safe-right:12px;'
                                       '--site-safe-top:24px;--site-safe-bottom:27px}')
            expect(page.locator('body')).to_have_css('padding-left', '38px')
            expect(page.locator('body')).to_have_css('padding-right', '12px')
            expect(page.locator('header')).to_have_css('top', '24px')
            bar = page.locator('.mobile_cta')
            expect(bar).to_have_css('padding-bottom', '35px')
            target = page.get_by_role('link', name='Обзор')
            self.assertGreaterEqual(target.bounding_box()['height'], 44)
            page.get_by_role('heading', name='Section 5').evaluate('(node) => node.scrollIntoView()')
            heading = page.get_by_role('heading', name='Section 5').bounding_box()
            banner = page.locator('header').bounding_box()
            self.assertGreaterEqual(heading['y'], banner['y'] + banner['height'] - 1)
            page.evaluate('scrollTo(0, document.body.scrollHeight)')
            terms = page.get_by_role('link', name='Read terms').bounding_box()
            self.assertLess(terms['y'] + terms['height'], bar.bounding_box()['y'])
            page.set_viewport_size({'width': 844, 'height': 390})
            expect(bar).to_be_hidden()
            expect(page.locator('body')).to_have_css('padding-bottom', '27px')
            expect(page.locator('body')).to_have_css('min-height', '390px')
            browser.close()

    def test_mobile_action_waits_for_scroll_and_keeps_keyboard_focus(self):
        from presets import block, project

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            action = block('mobile_cta', button='Action', url='https://example.org/')
            action['layout'] = {'mobile': {'bar_scroll': 180, 'bar_max_width': 414}}
            sections = [block('text', f'Section {index}', 'Content') for index in range(20)]
            site = project('Scroll test', '', '#112233', '#6644aa', [*sections, action])
            saved = server.store.create(site)
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 390, 'height': 650})
            page.goto(f'http://127.0.0.1:{server.server_port}/preview/{saved["id"]}')
            button = page.get_by_role('link', name='Action', include_hidden=True)
            expect(button).to_be_hidden()
            expect(page.locator('body')).to_have_css('padding-bottom', '0px')
            page.evaluate('scrollTo(0, 250)')
            expect(button).to_be_visible()
            button.focus()
            page.evaluate('scrollTo(0, 0)')
            expect(button).to_be_focused()
            button.evaluate('(link) => link.blur()')
            expect(button).to_be_hidden()
            page.evaluate('scrollTo(0, 250)')
            expect(button).to_be_visible()
            page.set_viewport_size({'width': 430, 'height': 650})
            expect(button).to_be_hidden()
            expect(page.locator('body')).to_have_css('padding-bottom', '0px')

            editor = browser.new_page(viewport={'width': 1366, 'height': 900})
            editor.goto(f'http://127.0.0.1:{server.server_port}/', wait_until='networkidle')
            editor.get_by_role('button', name='Scroll test', exact=True).click()
            editor.get_by_role('button', name='Смартфон', exact=True).click()
            preview = editor.frame_locator('#preview')
            bar = preview.locator('.mobile_cta')
            expect(bar).to_have_attribute('data-show-after', '180')
            expect(bar).to_be_hidden()
            preview.locator('body').evaluate('(el) => el.ownerDocument.defaultView.scrollTo(0, 250)')
            expect(bar).to_be_visible()
            browser.close()


    def test_mobile_performance_measures_two_scoped_connection_profiles(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            origin = f'http://127.0.0.1:{server.server_port}'
            page.goto(origin, wait_until='networkidle')
            page.get_by_role('button', name='Вес на смартфоне').click()
            report = page.get_by_role('dialog', name='Вес страницы на смартфоне')
            start = report.get_by_role('button', name='Измерить загрузку')
            profile = report.get_by_label('Профиль соединения')
            result = report.get_by_role('status')
            elapsed = {}
            for key in ('limited', 'mobile'):
                profile.select_option(key)
                with page.expect_response(lambda response: re.search(r'/mobile-load/[a-f0-9]{32}/site\.css$', response.url)) as styles:
                    start.click()
                self.assertTrue(styles.value.ok)
                prefix = styles.value.url.removesuffix('site.css')
                expect(result).to_have_text(re.compile(r'DOM готов за \d+ мс\. Страница загрузилась за \d+ мс\..*запросов \d+'), timeout=30000)
                elapsed[key] = int(re.search(r'Страница загрузилась за (\d+) мс', result.inner_text())[1])
                expect(start).to_be_enabled()
                self.assertEqual(page.request.get(prefix).status, 404)
            self.assertGreater(elapsed['limited'], 800)
            self.assertGreater(elapsed['limited'], elapsed['mobile'])
            browser.close()

    def test_image_optimizer_keeps_original_and_reduces_mobile_weight(self):
        from base64 import b64decode
        from render import mobile_performance

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1366, 'height': 900})
            origin = f'http://127.0.0.1:{server.server_port}'
            page.goto(origin, wait_until='networkidle')
            data = page.evaluate('''() => {
                const canvas = document.createElement('canvas');
                canvas.width = 1200;
                canvas.height = 720;
                const context = canvas.getContext('2d');
                const pixels = context.createImageData(canvas.width, canvas.height);
                let seed = 1;
                for (let i = 0; i < pixels.data.length; i += 4) {
                    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
                    pixels.data[i] = seed >>> 24;
                    pixels.data[i + 1] = seed >>> 16 & 255;
                    pixels.data[i + 2] = seed >>> 8 & 255;
                    pixels.data[i + 3] = 255;
                }
                context.putImageData(pixels, 0, 0);
                return canvas.toDataURL('image/png').split(',')[1];
            }''')
            png = b64decode(data)
            original = sha256(png).hexdigest() + '.png'
            page.get_by_label('Загрузить медиа').set_input_files(
                {'name': 'sample.png', 'mimeType': 'image/png', 'buffer': png})
            image = page.frame_locator('#preview').locator('.hero img')
            expect(image).to_have_attribute('src', '/assets/' + original)
            site = next(row for row in server.store.list() if row['name'] == 'Aviamasters')
            before = mobile_performance(server.store.get(site['id']), server.store.assets)
            page.get_by_role('button', name='Смартфон', exact=True).click()
            page.get_by_role('button', name='Адаптивность', exact=True).click()
            page.get_by_role('button', name='Создать облегчённую WebP-копию').click()
            compare = page.get_by_role('dialog', name='Мобильная WebP-копия')
            profile = compare.get_by_label('Профиль изображения')
            apply = compare.get_by_role('button', name='Применить WebP для смартфона')
            expect(apply).to_be_disabled()
            compare.get_by_role('button', name='Сравнить изображения').click()
            expect(compare.get_by_alt_text('Мобильная WebP-копия')).to_have_js_property('naturalWidth', 960)
            unchanged = server.store.get(site['id'])
            self.assertNotIn('layout', next(block for block in unchanged['blocks'] if block['kind'] == 'hero'))
            profile.select_option('compact')
            expect(compare.get_by_label('Длинная сторона, px')).to_have_value('480')
            expect(compare.get_by_label('Качество WebP, %')).to_have_value('55')
            compare.get_by_label('Качество WebP, %').fill('58')
            expect(profile).to_have_value('custom')
            profile.select_option('light')
            expect(compare.get_by_label('Качество WebP, %')).to_have_value('65')
            expect(apply).to_be_disabled()
            compare.get_by_role('button', name='Сравнить изображения').click()
            expect(compare.get_by_alt_text('Мобильная WebP-копия')).to_have_js_property('naturalWidth', 640)
            apply.click()
            expect(page.locator('#status')).to_contain_text('Мобильная копия сохранена', timeout=15000)
            saved = server.store.get(site['id'])
            after = mobile_performance(saved, server.store.assets)
            self.assertLess(after['totals']['initial'], before['totals']['initial'])
            hero = next(block for block in saved['blocks'] if block['kind'] == 'hero')
            mobile = hero['layout']['mobile']['image']
            self.assertEqual(hero['image'], original)
            self.assertTrue(mobile.endswith('.webp'))
            self.assertLess((server.store.assets / mobile).stat().st_size, len(png))
            expect(image).to_have_js_property('currentSrc', origin + '/assets/' + mobile)
            expect(image).to_have_js_property('naturalWidth', 640)
            page.get_by_role('button', name='Десктоп', exact=True).click()
            expect(image).to_have_js_property('currentSrc', origin + '/assets/' + original)
            browser.close()

    def test_mcp_roles_selector_and_reviewed_edit(self):
        import mcp_proposals
        import research
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            store = server.store
            project = next(p for p in store.list() if p['name']=='Aviamasters')
            ident = project['id']
            with store.connect() as db:
                dataset = research.save_dataset(db,'Studio keywords',[])
            mcp_proposals.request(store,ident,1,'add_block',kind='text',title='Reviewed section',body='For review',index=2)
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.locator('#mcp').click()
            panel = page.get_by_role('dialog',name='Предложения MCP')
            panel.get_by_text('Настроить аргументы локального MCP-клиента').click()
            output = panel.get_by_label('Аргументы доступа')
            expect(output).to_have_value(json.dumps(['--project',ident],separators=(',',':')))
            panel.get_by_label('Исследования',exact=True).check()
            expect(output).to_have_value('')
            panel.get_by_label('Набор для исследования').select_option(dataset['id'])
            panel.get_by_label('Редактор дизайна').check()
            panel.get_by_label('Снимки страниц').check()
            self.assertEqual(json.loads(output.input_value()),['--project',ident,'--role','research','--role',
                                                               'design-editor','--dataset',dataset['id'],'--allow-screenshots'])
            panel.get_by_text('Добавление блока · Ожидает решения').click()
            panel.get_by_text('Предпросмотр изменений').click()
            preview = panel.frame_locator('iframe[title="Предложенный вариант страницы"]')
            expect(preview.get_by_text('Reviewed section',exact=True)).to_be_visible()
            self.assertEqual(panel.locator('iframe').get_attribute('sandbox'),'')
            panel.get_by_role('button',name='Применить',exact=True).click()
            expect(panel.get_by_role('status')).to_have_text('Отметьте необходимые подтверждения.')
            self.assertEqual(store.get(ident)['revision'],1)
            panel.get_by_label('Проверил предложение и подтверждаю действие').check()
            panel.get_by_role('button',name='Применить',exact=True).click()
            expect(panel.get_by_role('status')).to_have_text('Применено')
            page.reload()
            page.locator('#projects').get_by_role('button',name='Aviamasters',exact=True).click()
            expect(page.frame_locator('#preview').get_by_text('Reviewed section',exact=True)).to_be_visible()
            item = store.get(ident)['blocks'][2]
            mcp_proposals.request(store,ident,2,'remove_block',block_id=item['id'])
            page.locator('#mcp').click()
            panel.get_by_text('Удаление блока',exact=False).first.click()
            panel.get_by_label('Проверил предложение и подтверждаю действие').check()
            panel.get_by_role('button',name='Применить',exact=True).click()
            expect(panel.get_by_role('status')).to_have_text('Отметьте необходимые подтверждения.')
            panel.get_by_label('Отдельно подтверждаю удаление блока').check()
            panel.get_by_role('button',name='Применить',exact=True).click()
            expect(panel.get_by_role('status')).to_have_text('Применено')
            self.assertEqual(store.get(ident)['revision'],3)
            self.assertNotIn(item,store.get(ident)['blocks'])
            browser.close()

    def test_mcp_archive_and_copy_use_reviewed_version(self):
        import mcp_proposals
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            store = server.store
            ident = next(p['id'] for p in store.list() if p['name']=='Aviamasters')
            mcp_proposals.request(store,ident,1,'create_backup')
            mcp_proposals.request(store,ident,1,'duplicate_project',name='New studio copy')
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.locator('#mcp').click()
            panel = page.get_by_role('dialog',name='Предложения MCP')
            for title, button in [('Резервная копия проекта','Скачать ZIP'),('Копия проекта','Применить')]:
                card = panel.locator('details').filter(has=page.locator('summary').filter(has_text=title+' · Ожидает решения'))
                card.locator('summary').first.click()
                card.get_by_label('Проверил предложение и подтверждаю действие').check()
                if button == 'Скачать ZIP':
                    with page.expect_download() as event:
                        card.get_by_role('button',name=button).click()
                    with ZipFile(event.value.path()) as z:
                        self.assertEqual(json.loads(z.read('project.json'))['project']['name'],'Aviamasters')
                    expect(panel.get_by_role('status')).to_have_text('Архив подготовлен')
                else:
                    card.get_by_role('button',name=button).click()
            expect(page.locator('#name')).to_have_text('New studio copy')
            page.reload()
            page.locator('#projects').get_by_role('button',name='New studio copy',exact=True).click()
            expect(page.frame_locator('#preview').locator('h1')).to_have_text('Aviamasters')
            self.assertEqual(store.get(ident)['revision'],1)
            browser.close()

    def test_mcp_forwards_briefs_without_sending_or_deploying(self):
        import mcp_proposals
        with TemporaryDirectory() as root, browser_server(root) as server, sync_playwright() as tools:
            store = server.store
            ident = next(p['id'] for p in store.list() if p['name']=='Aviamasters')
            mcp_proposals.request(store,ident,1,'generate_content',field='description',goal='Write a museum guide')
            mcp_proposals.request(store,ident,1,'request_deployment',provider='vercel')
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            sent = []
            page.on('request',lambda r: sent.append(r.url) if r.method=='POST' else None)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            for title, button, window in [('Задание для AI','Передать в AI-редактор','AI-редактор'),
                                          ('Запрос публикации','Открыть настройки публикации','Публикация Vercel')]:
                page.locator('#mcp').click()
                panel = page.get_by_role('dialog',name='Предложения MCP')
                card = panel.locator('details').filter(has=page.locator('summary').filter(has_text=title))
                card.locator('summary').first.click()
                card.get_by_label('Проверил предложение и подтверждаю действие').check()
                card.get_by_role('button',name=button).click()
                destination = page.get_by_role('dialog',name=window)
                expect(destination).to_be_visible()
                if window == 'AI-редактор':
                    expect(destination.get_by_label('Действие',exact=True)).to_have_value('generate')
                    expect(destination.get_by_label('Дополнительное задание и материалы')).to_have_value('Write a museum guide')
                    expect(destination.get_by_label('Ключ API',exact=True)).to_have_value('')
                    expect(destination.get_by_label('Разрешаю отправку текста')).not_to_be_checked()
                else:
                    expect(destination.locator('input[type=password]')).to_have_value('')
                destination.get_by_role('button',name='Закрыть',exact=True).click()
            self.assertFalse(any('/api/ai/generate' in url or '/api/publish' in url for url in sent))
            self.assertEqual(store.get(ident)['revision'],1)
            browser.close()

    def test_mcp_screenshots_show_requested_viewports(self):
        import asyncio
        from time import monotonic,sleep
        from mcp_server import make_mcp
        with TemporaryDirectory() as root, browser_server(root) as server:
            ident = server.store.list()[0]['id']
            mcp = make_mcp(server.store,[ident],screenshots=True)
            for name, width, height in [('get_mobile_screenshot',390,844), ('get_project_screenshot',1366,900)]:
                async def call(method,**args):
                    result = await mcp.call_tool(method,dict(project_id=ident,**args))
                    return json.loads(result[0].text)
                job = asyncio.run(call(name))
                until = monotonic()+55
                while True:
                    result = asyncio.run(call('get_task_status',task_id=job['task_id']))
                    if result['status'] not in ('queued','running') or monotonic()>until:
                        break
                    sleep(.2)
                self.assertEqual(result['status'],'ready',result.get('error'))
                image = b64decode(result['data'],validate=True)
                self.assertEqual(image[:8],b'\x89PNG\r\n\x1a\n')
                self.assertEqual(unpack('>II',image[16:24]),(width,height))

    def test_traffic_segments_offline_csv_link_comparison_and_history(self):
        from presets import block

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            store = server.store
            site = next(store.get(s['id']) for s in store.list() if s['name'] == 'Aviamasters')
            site['blocks'].append(block('links', 'List', 'Guide|https://walk.example/map?utm_source=guide'
                                        '&utm_campaign=summer&utm_medium=referral&private=omit'))
            store.save(site['id'], site, site['revision'])
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')

            def open_groups():
                expect(page.locator('#name')).to_have_text('Aviamasters')
                page.get_by_role('button', name='Аналитика сайта', exact=True).click()
                page.get_by_role('button', name='Источники, просмотры и UTM').click()
                return page.get_by_role('dialog', name='Источники, просмотры и UTM')

            panel = open_groups()
            panel.get_by_label('Группировка трафика').select_option('outbound')
            with page.expect_download() as download:
                panel.get_by_role('button', name='Скачать образец').click()
            sample = download.value.path().read_bytes()
            self.assertIn(b'utm_campaign', sample)
            panel.get_by_label('Агрегированные данные CSV').set_input_files(
                dict(name='visits.csv', mimeType='text/csv', buffer=sample))
            with patch('analytics.request') as network:
                panel.get_by_role('button', name='Импортировать CSV').click()
                expect(panel.get_by_role('cell', name='index.html')).to_be_visible()
                network.assert_not_called()
            page.reload()
            panel = open_groups()
            expect(panel.get_by_role('cell', name='summer')).to_be_visible()
            panel.get_by_label('Поиск в отчёте').fill('missing')
            expect(panel.get_by_text('Совпадений нет.')).to_be_visible()
            panel.get_by_label('Поиск в отчёте').fill('')
            with page.expect_download() as download:
                panel.get_by_role('button', name='Скачать отчёт CSV').click()
            exported = download.value.path().read_text(encoding='utf-8-sig')
            self.assertIn('guide,referral,summer,,,14,1,index.html', exported)
            self.assertNotIn('private', exported)
            page.once('dialog', lambda prompt: prompt.accept())
            panel.get_by_role('button', name='Удалить отчёт').click()
            expect(panel.get_by_text('Отчёт удалён.')).to_be_visible()
            expect(panel.get_by_role('table')).to_have_count(0)
            browser.close()

    def test_traffic_segments_ga4_and_failure_retains_report(self):
        from test_traffic_segments import ga_row

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            page.get_by_role('button', name='Аналитика сайта', exact=True).click()
            page.get_by_role('button', name='Источники, просмотры и UTM').click()
            panel = page.get_by_role('dialog', name='Источники, просмотры и UTM')
            panel.get_by_label('Источник данных').select_option('ga4')
            panel.get_by_label('Группировка трафика').select_option('device')
            panel.get_by_label('ID ресурса GA4').fill('1234')
            token = panel.get_by_label('OAuth Access Token')
            token.fill('sample-token')
            reports = [dict(rows=[ga_row(['desktop'], 9, 18)]), dict(rows=[ga_row(['desktop'], 2)]), {}]
            with patch('analytics.request', return_value=dict(reports=reports)):
                panel.get_by_role('button', name='Загрузить из GA4').click()
                expect(panel.get_by_role('cell', name='18')).to_be_visible()
            expect(token).to_have_value('')
            token.fill('sample-token')
            reports[0]['rowCount'] = 15
            with patch('analytics.request', return_value=dict(reports=reports)):
                panel.get_by_role('button', name='Загрузить из GA4').click()
                expect(panel.get_by_role('status')).to_contain_text('ограниченную выборку')
            expect(token).to_have_value('')
            expect(panel.get_by_role('cell', name='desktop')).to_be_visible()
            panel.get_by_role('button', name='К дневным отчётам').click()
            expect(page.get_by_role('dialog', name='Аналитика сайта')).to_be_visible()
            browser.close()

    def test_quality_report_filters_intent_and_opens_selected_block(self):
        from presets import project, block
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            site = server.store.create(project('Text sample', '', '#112233', '#223344', [
                block('hero', 'Trail'), block('text', 'Description', 'The the trail follows the river upstream.')]))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1280, 'height': 900})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Text sample', exact=True).click()
            page.get_by_role('button', name='Аудит текста').click()
            panel = page.get_by_role('dialog', name='Аудит текста')
            panel.get_by_label('Целевой поисковый запрос').fill('Морские прогулки')
            panel.get_by_role('button', name='Проверить по запросу').click()
            expect(panel.get_by_text('Ключевые слова запроса', exact=False)).to_be_visible()
            panel.get_by_label('Категория замечания').select_option('language')
            expect(panel.get_by_text('Ключевые слова запроса', exact=False)).to_have_count(0)
            expect(panel.get_by_text('The the', exact=True)).to_be_visible()
            panel.get_by_role('button', name='Открыть блок').click()
            expect(panel).not_to_be_visible()
            self.assertEqual(page.evaluate('state.selected'), site['blocks'][1]['id'])
            self.assertEqual(server.store.get(site['id']), site)
            browser.close()

    def test_refresh_official_sources_are_read_only_until_confirmed(self):
        from presets import project, block
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            site = server.store.create(project('Refresh test', '', '#112233', '#223344', [
                block('hero', 'Trail'), block('sources', 'Sources', 'Public manual|https://walk.example/help')]))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1280, 'height': 900})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Refresh test', exact=True).click()
            page.get_by_role('button', name='Обновление контента').click()
            panel = page.get_by_role('dialog', name='Обновление контента')
            with patch('competitors.fetch_html', side_effect=[
                ('<h1>First</h1>', 'https://walk.example/help'), ('<h1>Second</h1>', 'https://walk.example/help')
            ]) as request:
                panel.get_by_role('button', name='Проверить контент').click()
                sources = panel.get_by_text('Первоисточники · 1', exact=True)
                sources.click()
                snapshot = panel.get_by_role('button', name='Сохранить снимок источника')
                page.once('dialog', lambda prompt: prompt.dismiss())
                snapshot.click()
                request.assert_not_called()
                page.once('dialog', lambda prompt: prompt.accept())
                snapshot.click()
                expect(panel.get_by_text('Первый снимок', exact=False)).to_have_count(1)
                sources.click()
                page.once('dialog', lambda prompt: prompt.accept())
                snapshot.click()
                expect(panel.get_by_text('Снимок URL · Public manual', exact=False)).to_be_visible()
                self.assertEqual(request.call_count, 2)
            self.assertEqual(server.store.get(site['id']), site)
            browser.close()

    def test_index_monitor_batch_stops_on_quota_and_preserves_results(self):
        from presets import project, block
        from pages import change_page
        from provider_errors import QuotaExhausted
        from indexing import save as store_observation
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            store = server.store
            site = store.create(dict(project('Map collection', '', '#112233', '#223344', [block('hero', 'Trail')]),
                                     base='https://walk.example/'))
            for slug in ['east', 'west']:
                site = change_page(store, dict(id=site['id'], revision=site['revision'], action='create',
                                               name=slug.title(), slug=slug))
            with store.connect() as db:
                store_observation(db, site['id'], dict(url=site['base'], property=site['base'],
                    created='2023-02-12T00:00:00+00:00', report=dict(verdict='PASS')))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1280, 'height': 900})

            def open_panel():
                page.goto(f'http://127.0.0.1:{server.server_port}')
                page.get_by_role('button', name='Map collection', exact=True).click()
                page.get_by_role('button', name='Проверить индекс Google').click()
                return page.get_by_role('dialog', name='Индекс Google')

            panel = open_panel()
            expect(panel.get_by_text('Устарело', exact=False)).to_be_visible()
            replies = [dict(inspectionResult=dict(indexStatusResult=dict(verdict='FAIL'))), QuotaExhausted('google')]
            with patch('indexing.request', side_effect=replies) as request:
                panel.get_by_role('button', name='Выбрать доступные').click()
                expect(panel.get_by_text('Выбрано страниц — 3.', exact=False)).to_be_visible()
                panel.get_by_label('OAuth Access Token').fill('fixture-token')
                batch = panel.get_by_role('button', name='Проверить выбранные')
                page.once('dialog', lambda prompt: prompt.dismiss())
                batch.click()
                request.assert_not_called()
                page.once('dialog', lambda prompt: prompt.accept())
                batch.click()
                expect(panel.get_by_role('status')).to_contain_text('Сохранено результатов — 1 из 3.')
                expect(panel.get_by_text('Квота исчерпана', exact=False)).to_be_visible()
                expect(panel.get_by_label('OAuth Access Token')).to_have_value('')
                self.assertEqual(request.call_count, 2)
            panel = open_panel()
            expect(panel.get_by_text('Новая проблема · Оценка Google · FAIL')).to_be_visible()
            expect(panel.get_by_text('Квота исчерпана', exact=False)).to_be_visible()
            expect(panel.get_by_label('OAuth Access Token')).to_have_value('')
            browser.close()

    def test_index_diagnostics_fix_contextual_link_and_reopen(self):
        from presets import project, block
        from pages import change_page

        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            store = server.store
            site = store.create(dict(project('Route guide', '', '#112233', '#223344',
                                             [block('hero', 'Lake trail'), block('footer', 'Contact')]),
                                     base='https://walk.example/'))
            site = change_page(store, dict(id=site['id'], revision=1, action='create', name='Lake map', slug='map'))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 920}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.get_by_role('button', name='Route guide', exact=True).click()
            page.get_by_role('button', name='Проверить весь сайт').click()
            page.get_by_role('button', name='Диагностика индексации').click()
            panel = page.get_by_role('dialog', name='Диагностика индексации')
            panel.get_by_label('Тип наблюдения').select_option('risk')
            panel.get_by_label('Название или URL').fill('map.html')
            expect(panel.get_by_text('В экспортированных страницах не найдены входящие ссылки.')).to_be_visible()
            with page.expect_download() as download:
                panel.get_by_role('button', name='Скачать все наблюдения CSV').click()
            self.assertIn('unreachable', download.value.path().read_text(encoding='utf-8-sig'))
            page.keyboard.press('Escape')
            page.get_by_role('button', name='Внутренние ссылки', exact=True).click()
            choices = page.get_by_role('dialog', name='Внутренние ссылки')
            choices.get_by_label('Lake map').check()
            choices.get_by_role('button', name='Добавить выбранные ссылки').click()
            expect(choices).not_to_be_visible()
            self.assertEqual(store.get(site['id'])['revision'], site['revision'] + 1)
            page.reload()
            page.get_by_role('button', name='Route guide', exact=True).click()
            page.get_by_role('button', name='Проверить индекс Google', exact=True).click()
            page.get_by_role('button', name='Диагностика индексации').click()
            panel.get_by_label('Название или URL').fill('map.html')
            expect(panel.get_by_text('Доступна с главной', exact=True)).to_be_visible()
            expect(panel.get_by_text('Входящие страницы · index.html', exact=False)).to_be_visible()
            panel.get_by_role('button', name='Открыть map.html').click()
            expect(panel).not_to_be_visible()
            browser.close()

    def test_performance_audit_keeps_crux_separate_from_local_observations(self):
        from test_performance_audit import record
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            launcher = os.environ.get('STUDIO_CHROMIUM')
            worker = os.environ.get('STUDIO_CAPTURE_CHROMIUM') or launcher or tools.chromium.executable_path
            store = server.store
            original = store.get(store.list()[0]['id'])
            site = store.save(original['id'], dict(original, base='https://walk.example/'), original['revision'])
            browser = tools.chromium.launch(executable_path=launcher)
            page = browser.new_page(viewport={'width': 1440, 'height': 950})
            page.goto(f'http://127.0.0.1:{server.server_port}')

            def enter():
                page.locator('#projects').get_by_role('button', name=site['name'], exact=True).click()
                page.get_by_role('button', name='Проверить весь сайт').click()
                page.get_by_role('button', name='Скорость и Core Web Vitals', exact=True).click()
                return page.get_by_role('dialog', name='Скорость и Core Web Vitals')

            panel = enter()
            expect(panel.get_by_role('status')).to_contain_text('0 из 30')
            response = dict(record=record())
            panel.get_by_label('Ответ CrUX API').set_input_files(
                dict(name='crux.json', mimeType='application/json', buffer=json.dumps(response).encode()))
            panel.get_by_role('button', name='Импортировать CrUX').click()
            expect(panel.get_by_text('295 мс', exact=True)).to_be_visible()
            expect(panel.get_by_text('Требует улучшения', exact=True)).to_be_visible()
            with patch.dict(os.environ, STUDIO_CAPTURE_CHROMIUM=worker):
                panel.get_by_role('button', name='Измерить в браузере').click()
                expect(panel.get_by_role('status')).to_contain_text('2 из 30', timeout=40000)
            expect(panel.get_by_text('Без взаимодействий')).to_be_visible()
            expect(panel.get_by_text('Ошибки JavaScript · 0', exact=False)).to_be_visible()
            page.reload()
            panel = enter()
            expect(panel.locator('details')).to_have_count(2)
            page.once('dialog', lambda prompt: prompt.accept())
            panel.get_by_role('button', name='Удалить замер').first.click()
            expect(panel.locator('details')).to_have_count(1)
            expect(panel.get_by_text('295 мс', exact=True)).to_be_visible()
            self.assertEqual(store.get(site['id']), site)
            browser.close()

    def test_seo_report_matches_filtered_csv_and_keeps_project_intact(self):
        import csv
        from pages import change_page
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            original = server.store.get(server.store.list()[0]['id'])
            site = change_page(server.store, dict(id=original['id'], revision=original['revision'],
                                                 action='duplicate', slug='copy', name='Copy'))
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 950}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.locator('#projects').get_by_role('button', name=site['name'], exact=True).click()
            page.get_by_role('button', name='Проверить весь сайт').click()
            page.get_by_role('button', name='Сводный отчёт SEO и CSV').click()
            panel = page.get_by_role('dialog', name='Сводный отчёт SEO')
            panel.get_by_label('Страница отчёта').select_option('copy.html')
            panel.get_by_label('Важность').select_option('warning')
            panel.get_by_label('Проверка или источник').fill('Повторяется заголовок')
            expect(panel.locator('article')).to_have_count(1)
            with page.expect_download() as downloaded:
                panel.get_by_role('button', name='Скачать выборку CSV').click()
            with downloaded.value.path().open(encoding='utf-8-sig', newline='') as stream:
                row, = list(csv.DictReader(stream))
            self.assertEqual(row['Страница'], 'copy.html')
            self.assertEqual(row['Важность'], 'Предупреждения')
            self.assertIn('Повторяется заголовок', row['Результат'])
            panel.get_by_role('button', name='Подготовить безопасные исправления').click()
            fixes = page.get_by_role('dialog', name='Массовые исправления')
            expect(fixes.get_by_label(site['name'], exact=True)).to_be_checked()
            self.assertEqual(server.store.get(site['id']), site)
            browser.close()

    def test_competitor_history_offline_images_and_visual_changes(self):
        from test_competitor_studies import ADDRESS, HTML
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1390, 'height': 980}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.locator('#competitors').click()
            panel = page.get_by_role('dialog')
            panel.get_by_label('Публичный URL для сравнения').fill(ADDRESS)
            panel.get_by_text('Снимок экрана и дополнительные проверки', exact=True).click()
            panel.get_by_label('Снимок первого экрана').select_option('390')
            worker = os.environ.get('STUDIO_CAPTURE_CHROMIUM') or os.environ.get('STUDIO_CHROMIUM') or tools.chromium.executable_path
            with (patch.dict(os.environ, STUDIO_CAPTURE_CHROMIUM=worker), patch('importer.fetch_resource') as network,
                  patch('competitor_evidence.fetch_resource') as extra):
                for title, colour in [('Walk', 'green'), ('=Updated', 'red')]:
                    html = HTML.replace('Walk', title).replace('green', colour) + '<link rel="stylesheet" href="/ext.css">'
                    panel.get_by_label('Сохранённый HTML в UTF-8').set_input_files(
                        dict(name='page.html', mimeType='text/html', buffer=html.encode()))
                    panel.get_by_role('button', name='Сравнить файл').click()
                    expect(panel.locator('tbody tr').first.locator('td').last).to_have_text(title, timeout=45000)
                    expect(panel.locator('figure img')).to_have_js_property('naturalWidth', 390)
                network.assert_not_called()
                extra.assert_not_called()
            page.reload()
            page.locator('#competitors').click()
            panel.get_by_label('Публичный URL для сравнения').fill(ADDRESS)
            panel.get_by_role('button', name='История URL').click()
            panel.get_by_role('button', name='Показать различия').click()
            expect(panel.get_by_role('status')).to_contain_text('Оформление HTML и CSS')
            expect(panel.locator('.study-images img')).to_have_count(2)
            expect(panel.get_by_text('пикселей при пороге', exact=False)).to_be_visible()
            with page.expect_download() as downloaded:
                panel.get_by_role('button', name='Скачать различия CSV').click()
            self.assertIn("'=Updated", downloaded.value.path().read_text('utf-8-sig'))
            browser.close()

    def test_serp_period_to_competitor_study_pause_resume_and_export(self):
        from test_competitor_studies import ADDRESS, HTML, FIELDS, RESULTS
        import serp_archive
        from threading import Event
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440, 'height': 1050}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            ident = page.evaluate('state.project.id')
            with server.store.connect() as db:
                serp_archive.create(db, ident, dict(FIELDS, results=RESULTS))
                serp_archive.create(db, ident, dict(FIELDS, day='2026-10-15', results=RESULTS.replace('14 |', '3 |')))
            page.get_by_role('button', name='Снимки выдачи', exact=True).click()
            panel = page.get_by_role('dialog')
            panel.get_by_text('Динамика доменов до 2026-10-15').click()
            panel.get_by_role('button', name='Построить отчёт').click()
            expect(panel.locator('.geo-table tbody tr').first).to_contain_text('11')
            with page.expect_download() as downloaded:
                panel.get_by_role('button', name='Скачать динамику CSV').click()
            self.assertNotIn('ad.example', downloaded.value.path().read_text('utf-8-sig'))
            received, release = Event(), Event()

            def fetch(url, observation):
                received.set()
                if not release.wait(15):
                    raise ValueError('Timeout')
                observation.update(status=200)
                return HTML, url

            with patch('competitors.fetch_html', side_effect=fetch) as remote:
                panel.get_by_role('button', name='Подготовить исследование URL').click()
                expect(panel.get_by_label('По одному URL на строку')).to_have_value(ADDRESS + '\nhttps://old.example/')
                panel.get_by_role('button', name='Сохранить очередь').click()
                expect(panel.get_by_role('status')).to_contain_text('Проверено 0 из 2')
                page.once('dialog', lambda prompt: prompt.dismiss())
                panel.get_by_role('button', name='Запустить проверку').click()
                remote.assert_not_called()
                page.once('dialog', lambda prompt: prompt.accept())
                panel.get_by_role('button', name='Запустить проверку').click()
                try:
                    self.assertTrue(received.wait(5))
                    panel.get_by_role('button', name='Пауза').click()
                finally:
                    release.set()
                expect(panel.get_by_role('status')).to_contain_text('Проверено 1 из 2')
                page.reload()
                page.locator('#competitors').click()
                panel.get_by_text('Исследования · до 50 URL').click()
                expect(panel.get_by_label('Сохранённые исследования').locator('option')).to_contain_text('Coastal trails')
                panel.get_by_role('button', name='Открыть исследование').click()
                expect(panel.get_by_role('status')).to_contain_text('Проверено 1 из 2')
                page.once('dialog', lambda prompt: prompt.accept())
                panel.get_by_role('button', name='Запустить проверку').click()
                expect(panel.get_by_role('status')).to_contain_text('Проверено 2 из 2')
                self.assertEqual(remote.call_count, 2)
                with page.expect_download() as results:
                    panel.get_by_role('button', name='Скачать исследование CSV').click()
                saved = results.value.path().read_text('utf-8-sig')
                self.assertIn('Coastal trails', saved)
                self.assertNotIn('ad.example', saved)
                panel.get_by_role('button', name='Отчёт', exact=True).first.click()
                expect(panel.locator('tbody tr').first.locator('td').last).to_have_text('Walk')
            browser.close()

    def test_serp_backdated_result_remains_selected_outside_first_page(self):
        from test_competitor_studies import FIELDS, RESULTS
        import serp_archive
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            ident = page.evaluate('state.project.id')
            with server.store.connect() as db:
                for i in range(21):
                    serp_archive.create(db, ident, dict(FIELDS, results=RESULTS, query=f'Later {i}'))
            page.get_by_role('button', name='Снимки выдачи', exact=True).click()
            panel = page.get_by_role('dialog')
            panel.get_by_label('Поисковый запрос', exact=True).fill('Earliest observation')
            panel.get_by_label('Регион поиска').fill('BR')
            panel.get_by_label('Дата снимка').fill('2025-01-01')
            panel.get_by_label('Таблица результатов', exact=False).fill(RESULTS)
            panel.get_by_role('button', name='Сохранить снимок выдачи').click()
            expect(panel.get_by_role('heading', name='Earliest observation')).to_be_visible()
            browser.close()

    def test_reference_layout_profiles_coverage_and_export(self):
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            launcher = os.environ.get('STUDIO_CHROMIUM')
            worker = os.environ.get('STUDIO_CAPTURE_CHROMIUM') or launcher or tools.chromium.executable_path
            browser = tools.chromium.launch(executable_path=launcher)
            page = browser.new_page(viewport={'width': 1440, 'height': 1100}, accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.locator('#competitors').click()
            panel = page.get_by_role('dialog')
            panel.get_by_text('Исследования · до 50 URL').click()
            with patch('competitors.fetch_html') as remote:
                panel.get_by_role('button', name='Добавить 17 адресов из ТЗ').click()
                expect(panel.get_by_role('status')).to_contain_text('Добавлено 17')
                self.assertEqual(len(panel.get_by_label('По одному URL на строку').input_value().splitlines()), 17)
                remote.assert_not_called()
            panel.get_by_text('Исследования · до 50 URL').click()
            panel.get_by_text('Снимок экрана и дополнительные проверки', exact=True).click()
            panel.get_by_label('Снимок первого экрана').select_option('390')
            panel.get_by_label('Загрузить CSS этого сайта').check()
            panel.get_by_label('Публичный URL для сравнения').fill('https://demo.vercel.app/')
            html = b"""<title>Routes</title><style>
                body {font: 16px sans-serif} button {width:60px;height:48px;font-size:16px}
                @media(max-width: 500px){ p {font-size:11px;width:720px} button {width:25px;height:25px}
                h2{display:none} .cover{position:fixed;inset:0;z-index:30} }
                </style><link rel="stylesheet" href="https://demo.vercel.app/css"><h1>Explore</h1>
                <p>Pick a trail</p><button>Go</button><h2>Map</h2><div class="cover"></div>"""
            with patch.dict(os.environ, STUDIO_CAPTURE_CHROMIUM=worker), patch('importer.fetch_resource') as network:
                panel.get_by_label('Сохранённый HTML в UTF-8').set_input_files(
                    dict(name='trails.html', mimeType='text/html', buffer=html))
                panel.get_by_role('button', name='Сравнить файл').click()
                panel.get_by_text('Проверка вёрстки · 3 ширины').click(timeout=65000)
                network.assert_not_called()
            with page.expect_download() as downloaded:
                panel.get_by_role('button', name='Скачать замеры CSV').click()
            import csv
            with downloaded.value.path().open(encoding='utf-8-sig', newline='') as stream:
                phone, tablet, desktop = csv.DictReader(stream)
            self.assertGreater(int(phone['Переполнение, px']), 0)
            self.assertEqual([phone[k] for k in ('Тексты < 14 px', 'Цели < 44 px', 'Перекрыты', 'Скрытые заголовки')], ['1'] * 4)
            self.assertEqual([tablet['Переполнение, px'], desktop['Цели < 44 px']], ['0', '0'])
            page.reload()
            page.locator('#competitors').click()
            panel.get_by_role('button', name='Анализ референсов').click()
            panel.get_by_role('button', name='Файлы HTML').click()
            expect(panel.get_by_role('status')).to_contain_text('переполнение · 1')
            expect(panel.locator('.reference-groups')).to_contain_text('Vercel')
            panel.get_by_role('button', name='Мобильная версия', exact=True).click()
            with page.expect_download() as downloaded:
                panel.get_by_role('button', name='Скачать сравнение референсов CSV').click()
            with downloaded.value.path().open(encoding='utf-8-sig', newline='') as stream:
                row, = csv.DictReader(stream)
            self.assertEqual(row['Платформа'], 'Vercel')
            self.assertEqual(row['Переполнение, px'], phone['Переполнение, px'])
            self.assertEqual(row['Источник'], 'html')
            browser.close()

    def test_domain_timeline_batch_and_private_marks_reopen(self):
        from test_domain_evidence import NAME, entry
        from domain_archive import CDX

        def request(url, types, size, **kwargs):
            if url.startswith(CDX):
                rows = [['timestamp','original']] + [[entry(year)['timestamp'],entry(year)['original']] for year in [2018,2022]]
                return json.dumps(rows).encode(),url,'utf-8'
            html = ('<title>=Map</title><h1>Coast lighthouse water</h1>' if '2022' in url
                    else '<title>Tea</title><h1>Coffee brewery plants</h1>')
            return html.encode(),url,'utf-8'

        with (TemporaryDirectory() as directory, patch('domain_archive.fetch_resource',side_effect=request) as service,
              browser_server(directory) as server, sync_playwright() as tools):
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width':1420,'height':1024},accept_downloads=True)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            panel = page.get_by_role('dialog',name='Поиск домена')

            def open_panel():
                page.get_by_role('button',name='Поиск домена',exact=True).click()
                panel.get_by_text('История домена',exact=True).click()
                panel.get_by_text('Сравнение по годам',exact=True).click()

            open_panel()
            panel.get_by_label('Домен для истории').fill(NAME)
            panel.get_by_label('Названия для сверки').fill('Blue Harbor\nPrivate trademark')
            panel.get_by_role('button',name='Получить историю Wayback').click()
            expect(panel.get_by_text('Промежутки без сведений · 2019–2021')).to_be_visible()
            expect(panel.get_by_text('Совпало имя · Blue Harbor',exact=False)).to_be_visible()
            batch = panel.get_by_role('button', name='Изучить следующие снимки')
            page.once('dialog',lambda prompt:prompt.dismiss())
            batch.click()
            self.assertEqual(service.call_count,1)
            page.once('dialog',lambda prompt:prompt.accept())
            batch.click()
            expect(panel.get_by_text('Проверьте смену тематики.',exact=False)).to_be_visible()
            expect(batch).to_be_disabled()
            page.reload()
            open_panel()
            panel.get_by_label('Домены в этом проекте').select_option(NAME)
            expect(panel.get_by_label('Названия для сверки')).to_have_value('')
            expect(panel.get_by_text('Проверьте смену тематики.',exact=False)).to_be_visible()
            with page.expect_download() as saved:
                panel.get_by_role('button',name='Скачать историю домена CSV').click()
            text = saved.value.path().read_text('utf-8-sig')
            self.assertIn("'=Map", text)
            self.assertNotIn('Private trademark', text)
            self.assertEqual(service.call_count,3)
            browser.close()

    def test_removed_sitemap_path_confirmation_and_reopen(self):
        from test_reference_analysis import URL, HTML
        import competitors
        with TemporaryDirectory() as directory, browser_server(directory) as server, sync_playwright() as tools:
            browser = tools.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
            page = browser.new_page(viewport={'width': 1440,'height': 1024})
            page.goto(f'http://127.0.0.1:{server.server_port}')
            expect(page.locator('#name')).to_have_text('Aviamasters')
            ident = page.evaluate('state.project.id')
            with server.store.connect() as db:
                for paths in [['/old','/here'],['/here']]:
                    data = competitors.summarize(HTML, URL)
                    data['sitemap'] = dict(paths=paths, complete=True)
                    competitors.store_snapshot(db,ident,URL,dict(input='url',public=data))
            panel = page.get_by_role('dialog')

            def compare():
                page.locator('#competitors').click()
                panel.get_by_label('Публичный URL для сравнения').fill(URL)
                panel.get_by_role('button',name='История URL').click()
                panel.get_by_role('button',name='Показать различия').click()
                panel.get_by_text('Доступность исчезнувших путей').click()

            def missing(address,kind,limit,**kwargs):
                kwargs['observation']['status']=410
                kwargs['status_chain'].append(410)

            with patch('competitor_paths.fetch_resource',side_effect=missing) as request:
                compare()
                button = panel.get_by_role('button',name='Проверить выбранный путь')
                page.once('dialog',lambda prompt:prompt.dismiss())
                button.click()
                request.assert_not_called()
                page.once('dialog',lambda prompt:prompt.accept())
                button.click()
                expect(panel.get_by_text('Страница не найдена',exact=True)).to_be_visible()
                page.reload()
                compare()
                expect(panel.get_by_text('410',exact=True)).to_be_visible()
                request.assert_called_once()
            browser.close()


if __name__ == '__main__':
    unittest.main()
