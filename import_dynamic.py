"""Run preloaded public scripts against a virtual DOM in an offline Chromium worker."""
from dataclasses import dataclass
from html.parser import HTMLParser
import json
from secrets import token_hex
from time import monotonic
from urllib.parse import urldefrag, urljoin

import importer
from render import WEB, external
from site_screenshots import WORKER, browser_program, isolated_chromium

SCRIPT_COUNT = 8
SCRIPT_SIZE = 320 * 1024
SCRIPT_BUDGET = 720 * 1024
SCRIPT_TYPES = {'application/javascript', 'application/ecmascript', 'text/javascript',
                'text/ecmascript', 'application/x-javascript'}
INERT = {'template', 'noscript', 'iframe', 'object', 'form'}
WORKER_CSP = ("default-src 'none'; connect-src 'none'; worker-src blob:; script-src blob: 'unsafe-eval'; "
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


class PageScripts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.scripts = []
        self.inert = []
        self.current = None
        self.skipped = 0

    def handle_starttag(self, tag, attributes):
        if tag in INERT:
            self.inert.append(tag)
        if tag != 'script' or self.inert:
            return
        attrs = dict(attributes)
        kind = (attrs.get('type') or '').partition(';')[0].strip().lower()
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

    def handle_endtag(self, tag):
        if self.inert and self.inert[-1] == tag:
            self.inert.pop()
        if tag == 'script':
            self.current = None


def collect_scripts(html, source):
    parser = PageScripts()
    parser.feed(html)
    parser.close()
    result = []
    downloaded = {}
    modules = set()
    budget = SCRIPT_BUDGET
    deadline = monotonic() + 10
    for script in sorted(parser.scripts, key=lambda entry: entry.deferred):
        remaining = min(budget, SCRIPT_SIZE)
        try:
            if script.url:
                url = urldefrag(urljoin(source, script.url))[0]
                if not source or not external(url) or importer.origin(url) != importer.origin(source):
                    raise ValueError('Несовпадающий адрес скрипта.')
                if script.module and url in modules:
                    continue
                if url not in downloaded:
                    time_left = deadline - monotonic()
                    if time_left <= 0 or remaining <= 0:
                        raise ValueError('Лимит загрузки скриптов исчерпан.')
                    raw, _, charset = importer.fetch_resource(url, SCRIPT_TYPES, remaining,
                                                               time_limit=min(4, time_left), same_origin=True)
                    try:
                        downloaded[url] = raw.decode(charset, errors='replace')
                    except LookupError:
                        downloaded[url] = raw.decode('utf-8', errors='replace')
                code = downloaded[url]
            else:
                code = script.inline
            size = len(code.encode())
            if size > remaining:
                raise ValueError('Лимит размера скриптов исчерпан.')
        except ValueError:
            parser.skipped += 1
            continue
        if code.strip():
            result.append({'code': code, 'module': script.module})
            budget -= size
            if script.module and script.url:
                modules.add(url)
    return result, parser.skipped


def run_worker(program, html, source, scripts):
    distribution = (WEB / 'vendor' / 'linkedom-worker.js').read_text(encoding='utf-8')
    # Use the pinned DOM implementation as a classic worker in the opaque about:blank origin.
    bundle, declaration, _ = distribution.rpartition('\nexport {')
    if not declaration:
        raise ValueError('Не удалось загрузить модель DOM для динамического импорта.')
    worker = (WEB / 'import-dom-worker.js').read_text(encoding='utf-8')
    worker_code = ("const studioVirtualDOM = (() => { 'use strict';\n" + bundle
                   + '\nreturn {parseHTML, HTMLElement, Node, Event: GlobalEvent, CustomEvent, DOMParser};\n})();\n' + worker)
    config = {'workerCode': worker_code, 'token': token_hex(16),
              'input': {'html': html, 'source': source, 'scripts': scripts, 'limit': importer.MAX_BYTES}}
    page = ('<!doctype html><meta charset="utf-8">'
            f'<meta http-equiv="Content-Security-Policy" content="{WORKER_CSP}">')
    with isolated_chromium(program, extra_flags=('--js-flags=--max-old-space-size=96',)) as browser:
        browser.phase = 'обработка динамического HTML'
        browser.deadline = monotonic() + 8
        browser.call('Network.emulateNetworkConditions', offline=True, latency=0,
                     downloadThroughput=0, uploadThroughput=0)
        frame = browser.call('Page.getFrameTree')['frameTree']['frame']['id']
        browser.call('Page.setDocumentContent', frameId=frame, html=page)
        expression = '(' + RUN_SCRIPT + ')(' + json.dumps(config) + ')'
        reply = browser.call('Runtime.evaluate', expression=expression, awaitPromise=True, returnByValue=True)
    return reply.get('result', {}).get('value', {})


def restore(html, source):
    scripts, skipped = collect_scripts(html, source)
    warnings = []
    if skipped:
        warnings.append(f'Пропущено скриптов: {skipped}. Поддерживаются скрипты того же сайта и встроенные скрипты.')
    if not scripts:
        return html, 0, warnings + ['Поддерживаемые скрипты динамического содержимого отсутствуют.']
    program = browser_program()
    if not program:
        return html, 0, warnings + ['Для динамического импорта нужен Chromium, Chrome или Microsoft Edge.']
    if not WORKER.acquire(blocking=False):
        return html, 0, warnings + ['Chromium занят другим захватом. Использован статический HTML.']
    try:
        output = run_worker(program, html, source, scripts)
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
        return html, len(scripts), warnings
    return rendered, len(scripts), warnings
