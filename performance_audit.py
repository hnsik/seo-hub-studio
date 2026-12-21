"""Measure generated HTML in an isolated browser and import URL-level CrUX records."""
from base64 import b64encode
from datetime import date, datetime, UTC
from html import escape
import json
from math import isfinite
from pathlib import Path
import re
from secrets import token_hex
from time import monotonic, sleep
from uuid import uuid4

from internal_links import filename
from local_http import content_type
from render import canonical, page_data, site_files
import site_screenshots as capture
from storage import Conflict


METRICS = {'lcp': 'largest_contentful_paint', 'inp': 'interaction_to_next_paint',
           'cls': 'cumulative_layout_shift'}
SCRIPTS = {'site-motion.js', 'site-demo.js', 'site-order.js'}
OBSERVERS = """(() => {
  const metrics = window.__studioMeasurement = {
    lcp: null, cls: null, exceptions: 0, rejections: 0, brokenScripts: 0
  };
  addEventListener('error', e => {
    if (e.target instanceof HTMLScriptElement) metrics.brokenScripts++;
    if (e instanceof ErrorEvent) metrics.exceptions++;
  }, true);
  addEventListener('unhandledrejection', () => metrics.rejections++);
  const supports = type => PerformanceObserver.supportedEntryTypes.includes(type);
  if (supports('largest-contentful-paint')) {
    new PerformanceObserver(list => {
      for (const entry of list.getEntries()) metrics.lcp = Math.round(entry.startTime);
    }).observe({type:'largest-contentful-paint', buffered:true});
  }
  if (supports('layout-shift')) {
    metrics.cls = 0;
    let start = -Infinity, last = -Infinity, score = 0;
    new PerformanceObserver(list => {
      for (const entry of list.getEntries()) {
        if (entry.hadRecentInput) continue;
        if (entry.startTime - last >= 1000 || entry.startTime - start >= 5000) {
          start = entry.startTime;
          score = 0;
        }
        last = entry.startTime;
        score += entry.value;
        metrics.cls = Math.max(metrics.cls, score);
      }
    }).observe({type:'layout-shift', buffered:true});
  }
})()"""
SAMPLE = """(() => {
  const nav = performance.getEntriesByType('navigation')[0];
  if (document.readyState !== 'complete' || !nav?.loadEventEnd || !window.__studioMeasurement ||
      document.fonts.status !== 'loaded' || performance.now() - nav.loadEventEnd < 1500) return null;
  const paints = performance.getEntriesByName('first-contentful-paint');
  return {...window.__studioMeasurement, duration: Math.round(performance.now()),
          loaded: Math.round(nav.loadEventEnd), fcp: paints.length ? Math.round(paints[0].startTime) : null,
          overflow: Math.max(0, document.documentElement.scrollWidth - innerWidth)};
})()"""


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS performance_samples(
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL, page TEXT NOT NULL, body TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS samples_by_page ON performance_samples(project_id, page)')


def day(value):
    if isinstance(value, dict):
        fields = [value.get(name) for name in ('year', 'month', 'day')]
        if all(type(v) is int for v in fields):
            try:
                return date(*fields)
            except (ValueError, OverflowError):
                pass
    raise ValueError('Проверьте даты в collectionPeriod отчёта CrUX.')


def crux(content, url):
    """Keep only validated aggregates, never the original document, URL parameters or credentials."""
    if not url:
        raise ValueError('Сначала укажите и сохраните публичный адрес проекта.')
    if not isinstance(content, str) or len(content.encode('utf-8')) > 512 * 1024:
        raise ValueError('Нужен JSON CrUX размером до 512 КиБ.')
    try:
        record = json.loads(content.lstrip('\ufeff'))['record']
        key, period, metrics = (record[name] for name in ('key', 'collectionPeriod', 'metrics'))
        if not all(isinstance(obj, dict) for obj in (key, period, metrics)):
            raise TypeError
    except (KeyError, ValueError, RecursionError, TypeError):
        raise ValueError('Ожидается ответ CrUX API с полями record.key, collectionPeriod и metrics.') from None
    if key.get('url') != url or 'origin' in key:
        raise ValueError('Нужен отчёт для точного URL этой страницы. Данные всего домена не подходят.')
    device = key.get('formFactor', 'ALL_FORM_FACTORS')
    if device not in ('ALL_FORM_FACTORS', 'PHONE', 'TABLET', 'DESKTOP'):
        raise ValueError('Неизвестный тип устройства в отчёте CrUX.')
    connection = key.get('effectiveConnectionType', '')
    if connection not in ('', 'offline', 'slow-2G', '2G', '3G', '4G'):
        raise ValueError('Неизвестный тип сети в отчёте CrUX.')
    start, end = day(period.get('firstDate')), day(period.get('lastDate'))
    if end < start or end > datetime.now(UTC).date():
        raise ValueError('Период CrUX должен завершаться не позднее сегодняшней даты.')
    scores = {}
    for code, name in METRICS.items():
        if name not in metrics:
            scores[code] = None
            continue
        item = metrics[name]
        percentiles = item.get('percentiles') if isinstance(item, dict) else None
        p75 = percentiles.get('p75') if isinstance(percentiles, dict) else None
        if isinstance(p75, str) and re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,12})?', p75):
            p75 = float(p75)
        if type(p75) not in (float, int) or not 0 <= p75 <= 10**12 or not isfinite(p75):
            raise ValueError(f'Некорректное значение p75 для {code.upper()}.')
        scores[code] = p75
    if all(v is None for v in scores.values()):
        raise ValueError('Нет значений p75 для LCP, INP или CLS.')
    return dict(source='crux', device=device, connection=connection,
                start=start.isoformat(), end=end.isoformat(), **scores)


def offline_page(files, name):
    """Embed only the local resources referenced by the generated document."""
    def read(path):
        resource = capture.Resource(files[path], content_type(Path(path)))
        body = resource.payload()
        if len(body) > capture.MAX_RESOURCE:
            raise ValueError('Размер файла для замера превышает 16 МиБ.')
        return body, resource.mime

    source, _ = read(name)
    remaining = capture.TOTAL_RESOURCES - len(source)
    nonce = token_hex(16)
    policy = capture.EMBEDDED_POLICY + f"; script-src 'nonce-{nonce}'; worker-src 'none'"
    meta = f'<meta http-equiv="Content-Security-Policy" content="{escape(policy)}">'
    encoded = {}

    def replace(match):
        nonlocal remaining
        prefix, path = match.groups()
        if path not in files:
            return match[0]
        if prefix.startswith('<script'):
            if path not in SCRIPTS:
                return match[0]
            prefix = prefix.replace('<script', f'<script nonce="{nonce}"')
        elif path != 'site.css' and Path(path).suffix.lower() not in {
                '.png', '.jpg', '.jpeg', '.svg', '.webp', '.gif', '.avif', '.ico', '.woff2', '.woff', '.ttf'}:
            return match[0]
        if path not in encoded:
            body, mime = read(path)
            encoded[path] = f'data:{mime};base64,' + b64encode(body).decode('ascii')
        remaining -= len(encoded[path])
        return prefix + encoded[path] if remaining >= 0 else fail_limit()

    def fail_limit():
        raise ValueError('Размер встроенных файлов для замера превышает 40 МиБ.')

    if remaining < 0:
        fail_limit()
    html = re.sub(r'(<script(?: defer)? src="|(?:src|srcset|href|poster)="|url\(")'
                  r'((?:assets/)?[a-zA-Z0-9_.-]+)(?=")', replace, source.decode('utf-8'))
    # Install the policy before the first resource, keeping standards mode and the language on <html>.
    head = re.match(r'(?is)\s*<!doctype\s+html\s*>\s*<html\b[^>]*>\s*<head>', html)
    if head:
        return html[:head.end()] + meta + html[head.end():]
    return '<!doctype html>' + meta + re.sub(r'(?is)^\s*<!doctype\s+html\s*>', '', html)


def document_url(browser, html):
    # Creating a local Blob keeps Chromium's navigation timings, including a fresh paint timeline.
    parts = browser.transfer_parts(html)
    browser.phase = 'подготовка автономной страницы'
    result = browser.call('Runtime.callFunctionOn', objectId=parts, returnByValue=True,
                          functionDeclaration="""function() {
                              return URL.createObjectURL(new Blob(this, {type:'text/html;charset=utf-8'}));
                          }""")
    url = result.get('result', {}).get('value')
    if not isinstance(url, str) or not url.startswith('blob:'):
        raise ValueError('Chromium не создал автономную страницу для замера.')
    return url


def measure(files, name, width):
    if type(width) is not int or width not in capture.PROFILES:
        raise ValueError('Выберите ширину 390, 768 или 1366 пикселей.')
    program = capture.browser_program()
    if not program:
        raise ValueError('Для локальной проверки нужен установленный Chrome или Edge.')
    if not capture.WORKER.acquire(blocking=False):
        raise ValueError('Дождитесь завершения предыдущей проверки в браузере.')
    try:
        html = offline_page(files, name)
        with capture.isolated_chromium(program) as browser:
            height = capture.PROFILES[width]
            browser.phase = 'измерение производительности'
            browser.call('Page.enable')
            browser.call('Page.bringToFront')
            browser.call('Emulation.setFocusEmulationEnabled', enabled=True)
            browser.call('Emulation.setDeviceMetricsOverride', width=width, height=height,
                         deviceScaleFactor=1, mobile=width < 1000)
            browser.call('Page.addScriptToEvaluateOnNewDocument', source=OBSERVERS)
            url = document_url(browser, html)
            browser.phase = 'открытие автономной страницы'
            result = browser.call('Page.navigate', url=url)
            if result.get('errorText') or not result.get('loaderId'):
                error = result.get('errorText', '')
                reason = error if re.fullmatch(r'net::ERR_[A-Z_]+', error) else ''
                raise ValueError('Не удалось открыть локальную страницу для замера. ' + reason)
            browser.phase = 'сбор показателей отрисовки'
            deadline = monotonic() + 12
            wait_for_paint = None
            while monotonic() < deadline:
                reply = browser.call('Runtime.evaluate', returnByValue=True,
                                     expression='location.href === ' + json.dumps(url) + ' && ' + SAMPLE)
                data = reply.get('result', {}).get('value')
                if isinstance(data, dict):
                    if data.get('fcp') is None:
                        if wait_for_paint is None:
                            wait_for_paint = monotonic() + 1.5
                        if monotonic() < wait_for_paint:
                            sleep(.12)
                            continue
                    return dict(source='lab', width=width, height=height, inp=None, **data)
                sleep(.12)
            raise ValueError('Страница не завершила загрузку в отведённое время.')
    finally:
        capture.WORKER.release()


def context(store, db, data):
    if not isinstance(data.get('id'), str) or not isinstance(data.get('page', ''), str):
        raise ValueError('Выберите проект и страницу.')
    project = store.get_in_transaction(db, data['id'])
    if type(data.get('revision')) is not int or project['revision'] != data['revision']:
        raise Conflict('Проект изменился. Запустите проверку заново.')
    slug = data.get('page', '')
    page_data(project, slug)
    name = filename(slug)
    base = canonical(project)
    return project, name, base + (name if slug else '') if base else ''


def run(store, data):
    action = data.get('action')
    with store.connect() as db:
        project, name, url = context(store, db, data)
    if action == 'lab':
        row = measure(site_files(project, store.assets), name, data.get('width'))
    elif action == 'crux':
        row = crux(data.get('content'), url)
    elif action not in ('history', 'delete'):
        raise ValueError('Неизвестная операция с замерами.')
    with store.connect() as db:
        db.execute('BEGIN' if action == 'history' else 'BEGIN IMMEDIATE')
        context(store, db, data)
        owner = (project['id'], name)
        if action == 'delete':
            if not isinstance(data.get('sample'), str) or data.get('confirmed') is not True:
                raise ValueError('Подтвердите удаление замера.')
            removed = db.execute('DELETE FROM performance_samples WHERE project_id=? AND page=? AND id=?',
                                 (*owner, data['sample']))
            if not removed.rowcount:
                raise ValueError('Замер не найден.')
        elif action != 'history':
            row.update(id=uuid4().hex, created=datetime.now(UTC).isoformat(), revision=project['revision'], url=url)
            db.execute('INSERT INTO performance_samples(id, project_id, page, body) VALUES(?,?,?,?)',
                       (row['id'], *owner, json.dumps(row, allow_nan=False)))
            db.execute('''DELETE FROM performance_samples WHERE rowid IN (
                SELECT rowid FROM performance_samples WHERE project_id=? AND page=? ORDER BY rowid DESC LIMIT -1 OFFSET 30
            )''', owner)
        history = [json.loads(r[0]) for r in db.execute(
            'SELECT body FROM performance_samples WHERE project_id=? AND page=? ORDER BY rowid DESC', owner)]
    return dict(page=name, revision=project['revision'], url=url, history=history)


def latest_labs(db, project):
    """Return the last local run at each size only for this saved version."""
    by_page = {}
    for name, raw in db.execute(
            'SELECT page,body FROM performance_samples WHERE project_id=? ORDER BY rowid DESC', (project['id'],)):
        sample = json.loads(raw)
        if sample['source'] == 'lab' and sample['revision'] == project['revision']:
            by_page.setdefault(name, {}).setdefault(sample['width'], sample)
    return by_page


def latest_fields(db, project):
    """Most recent observation period per URL, device and connection, regardless of import order."""
    result = {}
    base = canonical(project)
    if not base:
        return result
    pages = {filename(slug): base + (filename(slug) if slug else '')
             for slug in ['', *(p['slug'] for p in project.get('pages', []))]}
    for name, raw in db.execute(
            'SELECT page,body FROM performance_samples WHERE project_id=? ORDER BY rowid DESC', (project['id'],)):
        sample = json.loads(raw)
        if sample['source'] != 'crux' or sample['url'] != pages.get(name):
            continue
        values = result.setdefault(name, {})
        key = (sample['device'], sample['connection'])
        if key not in values or sample['end'] > values[key]['end']:
            values[key] = sample
    return result
