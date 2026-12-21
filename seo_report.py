"""Read-only, revision-scoped SEO report. No requests to published pages or third parties."""
from collections import Counter
from datetime import datetime, UTC
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import index_diagnostics
from internal_links import filename
import link_checks
import media_library
import performance_audit
from render import (asset_path, block_media_names, canonical, indexable, mobile_audit, page_data,
                    site_files, translations)
from site_audit import check_site
from storage import Conflict

LEVELS = ('error', 'warning', 'advice', 'pass')
HEAVY = 512 * 1024


class Structure(HTMLParser):
    """Read headings and alternate links after all custom layout fragments have been rendered."""
    def __init__(self, raw):
        super().__init__()
        self.headings = []
        self.active = None
        self.languages = []
        self.missing_alt = 0
        self.unlabelled = 0
        self.viewport = False
        self.feed(raw.decode())
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
            self.active = tag
            self.headings.append([int(tag[1]), ''])
        elif tag == 'link' and 'alternate' in (attrs.get('rel') or '').casefold().split() and 'hreflang' in attrs:
            self.languages.append(((attrs.get('hreflang') or '').casefold(), attrs.get('href') or ''))
        elif tag == 'img' and 'alt' not in attrs and attrs.get('aria-hidden') != 'true':
            self.missing_alt += 1
        elif tag == 'meta' and (attrs.get('name') or '').casefold() == 'viewport':
            self.viewport = 'width=device-width' in (attrs.get('content') or '').lower().replace(' ', '')
        elif tag in ('input', 'select', 'textarea') and attrs.get('type') != 'hidden':
            if not any(attrs.get(name) for name in ('id', 'aria-label', 'aria-labelledby')):
                self.unlabelled += 1

    def handle_data(self, data):
        if self.active:
            self.headings[-1][1] += data

    def handle_endtag(self, tag):
        if self.active == tag:
            self.active = None

    def heading_issues(self):
        issues = []
        if sum(level == 1 for level, _ in self.headings) != 1:
            issues.append('Нужен один H1')
        previous = 0
        for level, text in self.headings:
            if not text.strip():
                issues.append(f'Пустой H{level}')
            if level > previous + 1:
                issues.append(f'Пропуск уровня перед H{level}')
            previous = level
        return list(dict.fromkeys(issues))


def expected_languages(project, page):
    base = canonical(project)
    if not base or not indexable(page):
        return []
    options = [(code.casefold(), base + (filename(slug) if slug else ''))
               for slug, code in translations(project, page.get('slug', '')) if indexable(page_data(project, slug))]
    return [*options, ('x-default', options[0][1])] if len(options) > 1 else []


def safe_target(value):
    # Avoid copying query strings, fragments or credentials from a stored external check into the table.
    if value.lower().startswith(('https://', 'http://')):
        parts = urlsplit(value)
        return urlunsplit((parts.scheme, parts.netloc.rsplit('@', 1)[-1], parts.path, '', ''))
    return value.split('?', 1)[0]


def technical_rows(project, page, files, directory, add):
    slug = page.get('slug', '')
    name = filename(slug)
    document = Structure(files[name])
    def check(label, issue, action, severity='warning'):
        add(name, severity if issue else 'pass', label, issue or 'Проверка пройдена.', action if issue else '')
    issues = document.heading_issues()
    check('Заголовки H1–H6', '. '.join(issues), 'Исправьте уровни заголовков в блоках или HTML страницы.')
    for field, label in [('title', 'Title'), ('description', 'Description')]:
        check(label, '' if page[field].strip() else 'Значение отсутствует.',
              'Заполните поле SEO или проверьте предложенные безопасные исправления.',
              'error' if field == 'title' else 'warning')
    expected = expected_languages(project, page)
    if expected or document.languages:
        wrong = Counter(expected) != Counter(document.languages)
        duplicate = len({code for code, _ in document.languages}) < len(document.languages)
        check('Hreflang', 'Проверьте набор языков, адреса и повторения.' if wrong or duplicate else '',
              'Сверьте доступные для индексации переводы, их языки, обратные ссылки и x-default.')
    check('Viewport', '' if document.viewport else 'Не задана ширина устройства.',
          'Проверьте метатег viewport.', 'error')
    check('Атрибут alt', f'У изображений нет атрибута alt · {document.missing_alt}.' if document.missing_alt else '',
          'Добавьте описание значимым картинкам. Для декоративных используйте пустой alt.')
    if document.unlabelled:
        add(name, 'advice', 'Доступность', f'Поля без ID или ARIA-подписи · {document.unlabelled}.',
            'Проверьте, что у каждого поля есть связанная подпись, например окружающий label.')
    for label, passed in mobile_audit(project, directory, slug):
        check('Смартфон · ' + label, '' if passed else 'Условие не выполнено.',
              'Откройте мобильные проверки и просмотрите страницу на трёх ширинах.')
    names = {n for block in page['blocks'] for n in block_media_names(block)}
    names.update(filter(None, [page.get('social_image'), project.get('favicon')]))
    for image in sorted(names):
        if Path(image).suffix.lower() in {'.mp4', '.webm'}:
            continue
        path = asset_path(image, directory)
        if path and (size := path.stat().st_size) > HEAVY:
            add(name, 'advice', 'Тяжёлое изображение', f'{image} · {size // 1024} КиБ.',
                'Проверьте видимый размер и подготовьте облегчённый вариант. Ориентир для файла — 512 КиБ.')


def link_rows(report, add):
    if not report:
        add('', 'advice', 'Ссылки и файлы', 'Для этой версии нет отчёта менеджера ссылок.',
            'В менеджере ссылок проверьте адреса проекта и целостность файлов.')
        return
    source = 'Проверка ссылок'
    date = report['checked_at']
    for issue in report['findings']:
        status = issue['status']
        level = {'broken': 'error', 'unknown': 'advice', 'redirected': 'warning'}[status]
        title = {'broken': 'Недоступный адрес или файл', 'unknown': 'Проверка не завершена',
                 'redirected': 'Перенаправление'}[status]
        target = safe_target(issue['target'])
        chain = ' → '.join(str(status) for status in issue.get('chain', []))
        action = ('Проверьте конечный адрес и замените цепочку прямой ссылкой, если это возможно.'
                  if status == 'redirected' else 'Откройте менеджер ссылок для проверки адреса или восстановления файла.')
        add(issue['page'], level, title, target + (' · ' + chain if chain else ''), action, source, date)
    skipped = report['counts'].get('skipped', 0)
    if skipped:
        add('', 'advice', 'Без проверки', f'Адресов без сетевой проверки · {skipped}.',
            'При наличии разрешения включите внешнюю проверку в менеджере ссылок.', source, date)
    if report['finding_count'] > len(report['findings']):
        add('', 'advice', 'Объём отчёта', 'Показана только сохранённая часть замечаний.',
            'Откройте полный список адресов в менеджере ссылок.', source, date)
    if report['counts'].get('ok', 0):
        add('', 'pass', 'Ссылки и файлы', f"Подтверждено · {report['counts']['ok']}.", '', source, date)


def build(store, data):
    observations = index_diagnostics.report(store, data)
    with store.connect() as db:
        db.execute('BEGIN')
        project = store.get_in_transaction(db, data['id'])
        if project['revision'] != observations['revision']:
            raise Conflict('Проект изменился. Обновите сводку.')
        previous = next((report for report in link_checks.history(db, project['id'])
                         if report['revision'] == project['revision']), None)
        unused = media_library.catalog(db, project, store.assets, scope='unused')['total']
        labs = performance_audit.latest_labs(db, project)
        fields = performance_audit.latest_fields(db, project)
    rows = []
    def add(page, level, title, message, action='', source='Текущий проект', checked=''):
        rows.append(dict(page=page, level=level, title=title, message=message,
                         action=action, source=source, checked=checked))
    if unused:
        add('', 'advice', 'Медиатека профиля', f'Вне сохранённых проектов · {unused}.',
            'Проверьте фильтр медиатеки. Эти файлы могут понадобиться для восстановления старых версий.')
    files = site_files(project, store.assets)
    for page in [project, *project.get('pages', [])]:
        technical_rows(project, page, files, store.assets, add)
    basic = check_site(project, store.assets)
    for finding in basic['findings']:
        add(finding['page'], finding['level'], 'Аудит сайта', finding['message'], 'Проверьте страницу в редакторе.')
    if len(basic['findings']) < basic['total']:
        add('', 'warning', 'Объём аудита', f"Первые 300 замечаний из {basic['total']}.",
            'Повторите проверку после исправления ошибок.')
    link_rows(previous, add)
    for row in observations['pages']:
        name = row['page']
        for entry in row['checks']:
            severity = {'risk': 'warning', 'unknown': 'advice', 'fact': 'warning', 'info': 'advice'}[entry['kind']]
            if entry['code'] in ('http', 'script', 'runtime', 'noindex', 'robots', 'exclusion_conflict'):
                severity = 'error'
            elif entry['code'] == 'http_ok':
                severity = 'pass' if entry['message'].startswith('HTTP 2') else 'warning'
            add(name, severity, 'Индексация', entry['message'], entry['action'], entry['source'], entry['date'])
        for width, sample in labs.get(name, {}).items():
            label = f'Лаборатория · {width} px'
            for metric, limit in [('lcp', 2500), ('cls', .1)]:
                value = sample[metric]
                if value is None:
                    add(name, 'advice', metric.upper(), 'Измерение отсутствует.', 'Повторите замер.', label, sample['created'])
                else:
                    text = f'{value:.4g}' + (' мс' if metric == 'lcp' else '')
                    add(name, 'advice' if value > limit else 'pass', metric.upper(), text,
                        'Сопоставьте с данными посетителей в отчёте CrUX.' if value > limit else '', label, sample['created'])
            if sample['overflow'] > 1:
                add(name, 'warning', 'Горизонтальная прокрутка', f"Выход за край · {sample['overflow']} px.",
                    'Проверьте ширину контейнеров и содержимое блоков.', label, sample['created'])
        if not labs.get(name):
            add(name, 'advice', 'Локальный замер', 'Для этой версии страницы нет замеров.',
                'В разделе «Скорость и Core Web Vitals» проверьте отрисовку и ошибки скриптов.')
        for (device, connection), sample in fields.get(name, {}).items():
            scope = ' · '.join(filter(None, ('CrUX', device, connection)))
            for metric, good, poor in [('lcp', 2500, 4000), ('inp', 200, 500), ('cls', .1, .25)]:
                value = sample[metric]
                status = 'advice' if value is None else 'pass' if value <= good else 'warning'
                label = metric.upper() + ' · p75'
                result = 'Нет данных' if value is None else f'{value:.4g}' + ('' if metric == 'cls' else ' мс')
                if value is not None and value > poor:
                    result += ' · Плохо'
                period = sample['start'] + ' — ' + sample['end']
                add(name, status, label, result + ' · ' + period,
                    'Сверьте период и устройство в отчёте Core Web Vitals.' if status != 'pass' else '',
                    scope, sample['created'])
    counts = Counter(r['level'] for r in rows)
    rows.sort(key=lambda r: (LEVELS.index(r['level']), r['page']))
    return dict(revision=project['revision'], generated=datetime.now(UTC).isoformat(), rows=rows,
                counts={level: counts[level] for level in LEVELS}, pages=[r['page'] for r in observations['pages']])
