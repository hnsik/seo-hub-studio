"""Run preloaded public scripts against a virtual DOM in an offline Chromium worker."""
from base64 import b64encode
from dataclasses import dataclass
from html.parser import HTMLParser
import json
from secrets import token_hex
from time import monotonic
from urllib.parse import urldefrag, urljoin

import importer
from import_modules import MAX_IMPORT_MAP, Modules, import_map
from render import WEB, external
from site_screenshots import WORKER, browser_program, isolated_chromium

SCRIPT_COUNT = 8
SCRIPT_SIZE = 320 * 1024
SCRIPT_BUDGET = 720 * 1024
SCRIPT_TYPES = {'application/javascript', 'application/ecmascript', 'text/javascript',
                'text/ecmascript', 'application/x-javascript'}
INERT = {'template', 'noscript', 'iframe', 'object', 'form'}
MODULE_ORIGIN = 'https://seo-studio-import.invalid'
WORKER_CSP = ("default-src 'none'; connect-src 'none'; worker-src blob:; script-src blob: 'unsafe-eval'{modules}; "
              "frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'")
RUN_SCRIPT = """({workerCode, input, token}) => new Promise(resolve => {
    const url = URL.createObjectURL(new Blob([workerCode], {type: 'text/javascript'}));
    let worker;
    const finish = value => {
        clearTimeout(timer);
        worker?.terminate();
        URL.revokeObjectURL(url);
        resolve(value);
    };
    const timer = setTimeout(() => finish({timeout: true}), 2800);
    try {
        worker = new Worker(url);
        worker.onerror = () => finish({failed: true});
        worker.onmessage = ({data}) => {
            if (data?.token === token && typeof data.html === 'string' && data.html.length <= input.limit) {
                finish({html: data.html, errors: data.errors, changed: data.changed});
            }
        };
        worker.postMessage({input, token});
    } catch (_) { finish({failed: true}); }
})"""


@dataclass
class Script:
    url: str
    inline: str = ''
    deferred: bool = False
    module: bool = False


@dataclass
class ScriptPlan:
    scripts: list[dict]
    modules: dict[str, bytes]
    skipped: int
    unavailable: int


class PageScripts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.scripts = []
        self.inert = []
        self.current = None
        self.skipped = 0
        self.base = None
        self.import_map = None
        self.reading_map = False

    def handle_starttag(self, tag, attributes):
        if tag in INERT:
            self.inert.append(tag)
        if self.inert:
            return
        attrs = dict(attributes)
        if tag == 'base' and self.base is None and attrs.get('href'):
            self.base = attrs['href']
        if tag != 'script':
            return
        kind = (attrs.get('type') or '').partition(';')[0].strip().lower()
        if kind == 'importmap' and self.import_map is None and not attrs.get('src'):
            self.import_map = ''
            self.reading_map = True
            return
        module = kind == 'module'
        if kind and not module and kind not in SCRIPT_TYPES:
            return
        if not module and 'nomodule' in attrs:
            self.skipped += 1
            return
        if len(self.scripts) >= SCRIPT_COUNT:
            self.skipped += 1
            return
        url = attrs.get('src') or ''
        self.current = Script(url, deferred=module or bool(url and 'defer' in attrs), module=module)
        self.scripts.append(self.current)

    def handle_data(self, data):
        if self.current is not None and not self.current.url:
            self.current.inline += data
        if self.reading_map:
            self.import_map += data[:MAX_IMPORT_MAP + 1]

    def handle_endtag(self, tag):
        if self.inert and self.inert[-1] == tag:
            self.inert.pop()
        if tag == 'script':
            self.current = None
            self.reading_map = False


def collect_scripts(html, source):
    parser = PageScripts()
    parser.feed(html)
    parser.close()
    scripts, downloaded = [], {}
    modules = Modules()
    budget = SCRIPT_BUDGET
    deadline = monotonic() + 10
    base = source
    if source and parser.base:
        try:
            candidate = urljoin(source, parser.base)
            if external(candidate) and importer.origin(candidate) == importer.origin(source):
                base = candidate
        except ValueError:
            pass

    def load(url):
        if not source or not external(url) or importer.origin(url) != importer.origin(source):
            raise ValueError('Несовпадающий адрес скрипта.')
        if url not in downloaded:
            time_left = deadline - monotonic()
            if time_left <= 0 or budget <= 0:
                raise ValueError('Лимит загрузки скриптов исчерпан.')
            raw, final, charset = importer.fetch_resource(url, SCRIPT_TYPES, min(budget, SCRIPT_SIZE),
                                                           time_limit=min(4, time_left), same_origin=True)
            try:
                code = raw.decode(charset, errors='replace')
            except LookupError:
                code = raw.decode('utf-8', errors='replace')
            downloaded[url] = code, final
        return downloaded[url]

    def reserve(code):
        nonlocal budget
        size = len(code.encode('utf-8'))
        if size > min(budget, SCRIPT_SIZE):
            raise ValueError('Лимит размера скриптов исчерпан.')
        budget -= size

    def dependency(url):
        code, final = load(url)
        if final not in modules.urls:
            reserve(code)
        return code, final

    for script in sorted(parser.scripts, key=lambda entry: entry.deferred):
        try:
            url = ''
            if script.url:
                url = urldefrag(urljoin(base, script.url))[0]
                if script.module and url in modules.urls:
                    continue
                code, final = load(url)
            else:
                code, final = script.inline, base
            if script.module and url and final in modules.urls:
                modules.urls[url] = modules.urls[final]
                continue
            if not code.strip():
                continue
            reserve(code)
            meta_url = final if url else source
            entry = ({'module': modules.add(code, final, url, meta_url=meta_url).filename}
                     if script.module else {'code': code})
            scripts.append(entry)
        except ValueError:
            parser.skipped += 1
    files = modules.preload(dependency, import_map(parser.import_map, base))
    return ScriptPlan(scripts, files, parser.skipped, modules.unavailable)


def intercept_modules(browser, modules):
    resources = {MODULE_ORIGIN + path: b64encode(code).decode('ascii') for path, code in modules.items()}

    def respond(method, params):
        if method != 'Fetch.requestPaused':
            return
        request = params['request']
        request_id = params['requestId']
        resource = resources.get(request['url']) if request['method'] == 'GET' else None
        if resource is None:
            browser.send('Fetch.failRequest', requestId=request_id, errorReason='BlockedByClient')
            return
        headers = {'Content-Type': 'text/javascript; charset=utf-8', 'Access-Control-Allow-Origin': '*',
                   'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}
        browser.send('Fetch.fulfillRequest', requestId=request_id, responseCode=200, body=resource,
                     responseHeaders=[{'name': name, 'value': value} for name, value in headers.items()])

    # The browser receives only these in-memory responses, even if a script tries a computed import.
    browser.on_event = respond
    browser.call('Fetch.enable')


def run_worker(program, html, source, plan):
    distribution = (WEB / 'vendor' / 'linkedom-worker.js').read_text(encoding='utf-8')
    # Both worker variants use the same pinned virtual DOM implementation.
    bundle, declaration, _ = distribution.rpartition('\nexport {')
    if not declaration:
        raise ValueError('Не удалось загрузить модель DOM для динамического импорта.')
    worker = (WEB / 'import-dom-worker.js').read_text(encoding='utf-8')
    worker_code = ("const studioVirtualDOM = (() => { 'use strict';\n" + bundle
                   + '\nreturn {parseHTML, HTMLElement, Node, Event: GlobalEvent, CustomEvent, DOMParser};\n})();\n' + worker)
    scripts = [dict(entry, module=MODULE_ORIGIN + entry['module']) if 'module' in entry else entry
               for entry in plan.scripts]
    config = {'token': token_hex(16), 'workerCode': worker_code,
              'input': {'html': html, 'source': source, 'scripts': scripts, 'limit': importer.MAX_BYTES}}
    policy = WORKER_CSP.format(modules=f' {MODULE_ORIGIN}' if plan.modules else '')
    page = ('<!doctype html><meta charset="utf-8">'
            f'<meta http-equiv="Content-Security-Policy" content="{policy}">')
    with isolated_chromium(program, extra_flags=('--js-flags=--max-old-space-size=96',)) as browser:
        browser.phase = 'обработка динамического HTML'
        browser.deadline = monotonic() + 8
        if plan.modules:
            intercept_modules(browser, plan.modules)
        else:
            browser.call('Network.emulateNetworkConditions', offline=True, latency=0,
                         downloadThroughput=0, uploadThroughput=0)
        frame = browser.call('Page.getFrameTree')['frameTree']['frame']['id']
        browser.call('Page.setDocumentContent', frameId=frame, html=page)
        expression = '(' + RUN_SCRIPT + ')(' + json.dumps(config) + ')'
        reply = browser.call('Runtime.evaluate', expression=expression, awaitPromise=True, returnByValue=True)
    return reply.get('result', {}).get('value', {})


def restore(html, source):
    plan = collect_scripts(html, source)
    warnings = []
    if plan.skipped:
        warnings.append(f'Пропущено скриптов: {plan.skipped}. Поддерживаются скрипты того же сайта и встроенные скрипты.')
    if plan.unavailable:
        warnings.append(f'Недоступно модульных зависимостей: {plan.unavailable}. '
                        'Поддерживаются строковые адреса JavaScript-файлов того же сайта в пределах бюджета импорта.')
    if not plan.scripts:
        return html, 0, warnings + ['Поддерживаемые скрипты динамического содержимого отсутствуют.']
    program = browser_program()
    if not program:
        return html, 0, warnings + ['Для динамического импорта нужен Chromium, Chrome или Microsoft Edge.']
    if not WORKER.acquire(blocking=False):
        return html, 0, warnings + ['Chromium занят другим захватом. Использован статический HTML.']
    try:
        output = run_worker(program, html, source, plan)
        rendered = output.get('html', '')
        if not isinstance(rendered, str) or len(rendered.encode()) > importer.MAX_BYTES:
            raise ValueError('Слишком большой результат выполнения.')
    except (OSError, ValueError):
        output = {'failed': True}
    finally:
        WORKER.release()
    if output.get('timeout'):
        return html, 0, warnings + ['Истекло время выполнения скриптов. Использован статический HTML.']
    if output.get('failed') or not output.get('html'):
        return html, 0, warnings + ['Chromium не подготовил динамическое содержимое. Использован статический HTML.']
    if type(output.get('errors')) is int and output['errors'] > 0:
        warnings.append(f'В изолированном браузере завершились ошибкой скрипты: {output["errors"]}. '
                        'Внешние зависимости и сетевые запросы внутри скриптов недоступны.')
    if not output.get('changed'):
        warnings.append('Выполнение скриптов не изменило HTML страницы.')
        return html, len(plan.scripts), warnings
    return rendered, len(plan.scripts), warnings
