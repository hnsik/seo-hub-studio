"""Read-only index diagnostics for the exact static export and matching saved URL observations."""
from collections import Counter, defaultdict
import csv
from html.parser import HTMLParser
from io import StringIO
from pathlib import Path
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

from duplicate_content import CONTENT_KINDS, normalize_page
from editorial import text_kind
from importer import detect_noindex
from import_modules import javascript_parser
import indexing
from internal_links import authored_graph, filename, local_page
from keywords import tokens
import performance_audit
from render import canonical, indexable, site_files
from research import spreadsheet_cell
import site_health
from storage import Conflict


class Markup(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.canonicals = []
        self.noindex = False
        self.links = set()
        self.scripts = set()
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == 'link' and 'canonical' in (attrs.get('rel') or '').casefold().split():
            self.canonicals.append(attrs.get('href') or '')
        if tag == 'meta' and (attrs.get('name') or '').casefold() in ('robots', 'googlebot'):
            self.noindex |= detect_noindex(attrs.get('content') or '')
        if tag == 'a' and attrs.get('href'):
            self.links.add(attrs['href'])
        if tag == 'script' and attrs.get('src'):
            self.scripts.add(attrs['src'])


def sitemap(files):
    if 'sitemap.xml' not in files:
        return 'missing', Counter()
    try:
        root = ElementTree.fromstring(files['sitemap.xml'])
    except ElementTree.ParseError:
        return 'invalid', Counter()
    if root.tag != '{http://www.sitemaps.org/schemas/sitemap/0.9}urlset':
        return 'invalid', Counter()
    return 'ok', Counter(item.findtext('{*}loc', '').strip() for item in root)


def script_status(files, name):
    resource = files.get(name.lstrip('/'))
    if resource is None or isinstance(resource, Path) and not resource.is_file():
        return 'missing'
    try:
        raw = resource.read_bytes() if isinstance(resource, Path) else resource
        return 'error' if javascript_parser().parse(raw).root_node.has_error else 'ok'
    except (OSError, ValueError):
        return 'unknown'


def graph(base, markup):
    incoming = defaultdict(set)
    outgoing = defaultdict(set)
    for name, info in markup.items():
        if name == '404.html':
            continue
        for address in info.links:
            target = local_page(base, address)
            if target in markup and target != name:
                incoming[target].add(name)
                outgoing[name].add(target)
    reachable = set()
    pending = ['index.html']
    while pending:
        name = pending.pop()
        if name not in reachable:
            reachable.add(name)
            pending.extend(outgoing[name] - reachable)
    return incoming, reachable


def evidence(row, code, message, action, *, source='Экспорт', kind='fact', date=''):
    row['checks'].append(dict(code=code, message=message, action=action, source=source, kind=kind, date=date))


def remote_checks(row, health, google):
    if not health:
        evidence(row, 'unknown_http', 'Нет сохранённого ответа сервера по этому адресу.',
                 'Выполните проверку опубликованного URL.', kind='unknown')
    if health:
        origin = dict(source='Проверка URL', date=health['created'])
        status = health.get('http')
        if status is not None and status >= 400:
            evidence(row, 'http', f'HTTP {status}.', 'Проверьте путь, права доступа и ответ хостинга.', **origin)
        elif health.get('error'):
            evidence(row, 'unavailable', 'Проверка адреса не завершилась. ' + health['error'][:250],
                     'Сверьте DNS и HTTPS, повторите проверку опубликованного URL.', kind='unknown', **origin)
        elif status is not None:
            evidence(row, 'http_ok', f'HTTP {status}.', '', kind='info', **origin)
        if health.get('url') and health['url'] != row['url']:
            evidence(row, 'redirect', 'Конечный адрес отличается от запрошенного.',
                     'Сверьте перенаправление и canonical конечной страницы.', **origin)
        if health.get('robots') == 'blocked':
            evidence(row, 'remote_robots', 'Проверка robots.txt обнаружила запрет для Googlebot.',
                     'Проверьте правила обхода этого пути на хостинге.', **origin)
        if health.get('sitemap') in ('missing', 'invalid'):
            evidence(row, 'remote_map', 'При проверке сайта не удалось найти корректную карту сайта.',
                     'Сверьте путь в robots.txt и содержимое опубликованного sitemap.xml.', **origin)
        for message in health.get('findings', []):
            if 'robots.txt' not in message:
                evidence(row, 'remote_markup', message, 'Сравните опубликованный HTML с текущим экспортом.', **origin)
    if google:
        origin = dict(source='Search Console', date=google['created'])
        data = google['report']
        summary = ' · '.join(filter(None, (data.get('verdict'), data.get('coverageState'))))
        if summary:
            evidence(row, 'google_status', summary, '', kind='info', **origin)
        for key, ok, action in (
                ('indexingState', 'INDEXING_ALLOWED', 'Проверьте meta robots и заголовок X-Robots-Tag.'),
                ('robotsTxtState', 'ALLOWED', 'Проверьте доступ Googlebot к этому пути в robots.txt.'),
                ('pageFetchState', 'SUCCESSFUL', 'Повторите проверку опубликованного URL и сравните ответ сервера.')):
            value = data.get(key)
            if value and value != ok:
                evidence(row, key, f'{key} · {value}', action,
                         kind='unknown' if 'UNSPECIFIED' in value else 'fact', **origin)
        for key in ('googleCanonical', 'userCanonical'):
            if data.get(key) and data[key] != row['url']:
                evidence(row, key, f"{key} · {data[key]}",
                         'Сверьте основной адрес, дубли и ссылки на альтернативные страницы.', **origin)
    if not google:
        evidence(row, 'unknown_index', 'Нет сохранённой проверки Google для этого адреса.',
                 'Если ресурс подтверждён, запросите статус точного URL в Search Console.', kind='unknown')


def analyze(project, files, health=(), google=()):
    base = canonical(project)
    pages = {filename(p.get('slug')): p for p in [project, *project.get('pages', [])]}
    markup = {name: Markup(files[name].decode('utf-8')) for name in pages}
    incoming, reachable = graph(base, markup)
    authored, _ = authored_graph(project)
    robots = RobotFileParser()
    robots.parse(files.get('robots.txt', b'').decode('utf-8').splitlines())
    map_state, urls = sitemap(files)
    names = {name for page in markup.values() for name in page.scripts}
    scripts = {name: script_status(files, name) for name in names}
    by_content = defaultdict(list)
    for name, page in pages.items():
        if indexable(page):
            digest = normalize_page(project, page)[2]
            if digest:
                by_content[digest].append(name)
    duplicates = {name: [p for p in values if p != name]
                  for values in by_content.values() if len(values) > 1 for name in values}
    rows = []
    # Both history APIs return newest observations first. Never attach a different URL's evidence.
    by_url = {r['requested']: r for r in reversed(health) if r.get('requested')}
    by_google = {r['url']: r for r in reversed(google) if r.get('url')}
    for name, page in pages.items():
        html = markup[name]
        expected = base + (name if name != 'index.html' else '') if base else ''
        enabled = indexable(page)
        row = dict(page=name, name=page['name'], url=expected, enabled=enabled, noindex=html.noindex,
                   incoming=sorted(incoming[name]), contextual=sorted(authored[name]), reachable=name in reachable,
                   sitemap=bool(expected and urls[expected]), canonical=html.canonicals, checks=[])
        rows.append(row)
        if not enabled:
            evidence(row, 'excluded', 'Страница исключена настройкой проекта или служит страницей 404.',
                     'Оставьте исключение для служебных страниц. Иначе проверьте настройку noindex.', kind='info')
            if not html.noindex or row['sitemap']:
                evidence(row, 'exclusion_conflict', 'Экспорт не соответствует исключению.',
                         'Проверьте наличие noindex и удалите страницу из sitemap.xml.')
            if expected and (expected in by_url or expected in by_google):
                remote_checks(row, by_url.get(expected), by_google.get(expected))
            continue
        if not base:
            evidence(row, 'base', 'У проекта нет корректного публичного адреса. В экспорт включён запрет индексации.',
                     'Укажите адрес сайта в настройках и заново выгрузите сайт.')
        else:
            if html.noindex:
                evidence(row, 'noindex', 'В HTML обнаружен noindex.',
                         'Проверьте запрет индексации в настройках страницы и заново выполните экспорт.')
            if 'robots.txt' not in files or not robots.can_fetch('Googlebot', expected):
                evidence(row, 'robots', 'Нет robots.txt или путь закрыт для Googlebot.',
                         'Проверьте правила Allow и Disallow в корне сайта.')
            if map_state != 'ok' or urls[expected] != 1:
                evidence(row, 'sitemap', 'Проверьте карту сайта. Для URL ожидается ровно одна запись.',
                         'Проверьте домен, путь и единственную запись loc в sitemap.xml.')
            if html.canonicals != [expected]:
                evidence(row, 'canonical', 'Canonical отсутствует, повторяется или указывает на другой адрес.',
                         'Укажите один основной URL и проверьте его в опубликованном HTML.')
        if name not in reachable:
            message = ('До страницы нет пути с главной.' if incoming[name]
                       else 'В экспортированных страницах не найдены входящие ссылки.')
            evidence(row, 'unreachable', message, 'Добавьте ссылку с подходящей доступной страницы и проверьте меню.',
                     kind='risk')
        if name in duplicates:
            evidence(row, 'duplicate', 'Совпадает основной текст · ' + ', '.join(duplicates[name]),
                     'Сравните назначение страниц и оставьте самостоятельный материал или объедините дубли.',
                     kind='risk')
        word_count = sum(len(tokens(item['body'])) for item in page['blocks']
                         if text_kind(item['kind']) in CONTENT_KINDS)
        if word_count < 12:
            evidence(row, 'short', 'Мало основного текста в блоках.',
                     'Проверьте, отвечает ли страница на запрос. При необходимости добавьте пояснение.', kind='risk')
        for src in sorted(html.scripts):
            if scripts[src] != 'ok':
                reason = {'missing': 'файл отсутствует', 'error': 'ошибка синтаксиса',
                          'unknown': 'не удалось проверить синтаксис'}[scripts[src]]
                evidence(row, 'script', f'JavaScript · {src} · {reason}.',
                         'Сверьте файлы сайта и проверьте страницу в браузере с открытой консолью.',
                         kind='unknown' if scripts[src] == 'unknown' else 'fact')
        if base:
            remote_checks(row, by_url.get(expected), by_google.get(expected))
    return dict(revision=project['revision'], pages=rows, base=base,
                totals=dict(Counter(c['kind'] for row in rows for c in row['checks'])))


def report(store, data):
    with store.connect() as db:
        db.execute('BEGIN')
        project = store.get_in_transaction(db, data.get('id'))
        if type(data.get('revision')) is not int or project['revision'] != data['revision']:
            raise Conflict('Проект изменился. Откройте диагностику заново.')
        health = site_health.history(db, project['id'])
        google = indexing.history(db, project['id'], limit=250)
        labs = performance_audit.latest_labs(db, project)
    result = analyze(project, site_files(project, store.assets), health, google)
    for row in result['pages']:
        for width, sample in sorted(labs.get(row['page'], {}).items()):
            failures = sample['exceptions'] + sample['rejections'] + sample['brokenScripts']
            if failures:
                evidence(row, 'runtime', f'Ошибки JavaScript при загрузке в браузере ({width} px) · {failures}.',
                         'Проверьте в консоли браузера загрузку скриптов и ошибки выполнения.',
                         source='Локальный замер', date=sample['created'])
                result['totals']['fact'] = result['totals'].get('fact', 0) + 1
    return result


def export_csv(data):
    stream = StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(['Версия', 'Страница', 'URL', 'Входящие страницы', 'Доступна с главной', 'Тип',
                     'Источник', 'Дата наблюдения', 'Код', 'Наблюдение', 'Рекомендация'])
    labels = {'fact': 'Факт', 'risk': 'Предположение', 'unknown': 'Нет данных', 'info': 'Сведения'}
    for row in data['pages']:
        for entry in row['checks'] or [dict(kind='info', source='Экспорт', date='', code='', message='', action='')]:
            values = [data['revision'], row['page'], row['url'], ', '.join(row['incoming']),
                      'Да' if row['reachable'] else 'Нет', labels[entry['kind']], entry['source'],
                      entry['date'], entry['code'], entry['message'], entry['action']]
            writer.writerow(spreadsheet_cell(value) for value in values)
    return stream.getvalue().encode('utf-8-sig')
