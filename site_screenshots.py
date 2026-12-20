"""Capture two offline documents through a short-lived Chromium profile."""
from base64 import b64decode, b64encode
from contextlib import contextmanager
from dataclasses import dataclass
from html import escape
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
from secrets import token_hex
from shutil import which
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Event, Lock, Thread
from time import monotonic, sleep
from urllib.parse import urlsplit

from render import WEB, render
from local_http import content_type

PROFILES = {390: 844, 768: 1024, 1366: 900}
MAX_RESOURCE = 16 * 1024 * 1024
WORKER = BoundedSemaphore(1)
REBUILT_POLICY = ("default-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self'; font-src 'self'; "
                  "form-action 'none'; base-uri 'none'")
EMBEDDED_POLICY = ("default-src 'none'; style-src 'unsafe-inline' data:; img-src data:; font-src data:; "
                   "form-action 'none'; base-uri 'none'")
TOTAL_RESOURCES = 40 * 1024 * 1024


def browser_program():
    configured = os.environ.get('STUDIO_CAPTURE_CHROMIUM') or os.environ.get('STUDIO_CHROMIUM', '')
    if configured:
        path = Path(configured)
        return str(path) if path.is_absolute() and path.is_file() else ''
    if os.name == 'nt':
        for variable in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA'):
            folder = os.environ.get(variable)
            if not folder or not Path(folder).is_absolute():
                continue
            for browser in ('Microsoft/Edge/Application/msedge.exe', 'Google/Chrome/Application/chrome.exe'):
                path = Path(folder) / browser
                if path.is_file():
                    return str(path)
    else:
        for browser in ('chromium', 'chromium-browser', 'google-chrome', 'microsoft-edge'):
            if path := which(browser):
                return str(Path(path).resolve())
    return ''


def target_socket(profile, process):
    deadline = monotonic() + 9
    while monotonic() < deadline:
        if process.poll() is not None:
            raise ValueError('Chromium завершился до подготовки снимков.')
        port_file = profile / 'DevToolsActivePort'
        try:
            port = int(port_file.read_text(encoding='utf-8').splitlines()[0])
            if not 1 <= port <= 65535:
                raise ValueError
            connection = HTTPConnection('127.0.0.1', port, timeout=1)
            try:
                connection.request('GET', '/json/list')
                targets = json.loads(connection.getresponse().read(32768))
            finally:
                connection.close()
            for target in targets:
                endpoint = urlsplit(target.get('webSocketDebuggerUrl', ''))
                if target.get('type') == 'page' and re.fullmatch(r'/devtools/page/[a-fA-F0-9]+', endpoint.path):
                    return f'ws://127.0.0.1:{port}{endpoint.path}'
        except (OSError, ValueError, IndexError):
            pass
        sleep(0.08)
    raise ValueError('Chromium не открыл сеанс для снимков.')


def external_environment(bundle):
    environment = os.environ.copy()
    root = os.path.normcase(os.path.normpath(bundle))
    kept = []
    for entry in environment.get('PATH', '').split(os.pathsep):
        location = os.path.normcase(os.path.normpath(entry.strip('"')))
        if location != root and not location.startswith(root + os.sep):
            kept.append(entry)
    environment['PATH'] = os.pathsep.join(kept)
    return environment


def launch_browser(args):
    options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    if os.name != 'nt' or not getattr(sys, 'frozen', False):
        return subprocess.Popen(args, **options)

    from ctypes import WinDLL, WinError, get_last_error, wintypes

    # The bootloader sets the DLL directory and the Qt runtime hook prepends it to PATH.
    bundle = sys._MEIPASS
    options['env'] = external_environment(bundle)
    set_directory = WinDLL('kernel32', use_last_error=True).SetDllDirectoryW
    set_directory.argtypes = [wintypes.LPCWSTR]
    set_directory.restype = wintypes.BOOL
    if not set_directory(None):
        raise WinError(get_last_error())
    try:
        return subprocess.Popen(args, **options)
    finally:
        set_directory(bundle)


class CaptureDisconnected(ValueError):
    """Chromium closed the DevTools connection during capture."""


@contextmanager
def isolated_chromium(program, *, extra_flags=()):
    try:
        from websockets.sync.client import connect
        from websockets.exceptions import ConnectionClosed, WebSocketException
    except ImportError as exc:
        raise ValueError('Для захвата снимков установите зависимости из requirements-code.txt.') from exc
    phase = 'запуск браузера'
    session = None
    try:
        with TemporaryDirectory(prefix='seo-studio-screenshots-', ignore_cleanup_errors=True) as directory:
            profile = Path(directory)
            args = [program, '--headless=new', '--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1',
                    f'--user-data-dir={profile}', '--no-first-run', '--no-default-browser-check', '--disable-background-networking',
                    '--disable-component-update', '--disable-extensions', '--disable-sync', '--no-proxy-server',
                    '--disable-breakpad', '--disable-crash-reporter', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
                    '--force-color-profile=srgb', '--hide-scrollbars', *extra_flags, 'about:blank']
            process = launch_browser(args)
            try:
                endpoint = target_socket(profile, process)
                phase = 'подключение к локальному браузеру'
                with connect(endpoint, proxy=None, open_timeout=3, close_timeout=1,
                             max_size=12 * 1024 * 1024, compression=None) as socket:
                    session = BrowserSession(socket)
                    try:
                        yield session
                    finally:
                        try:
                            session.send('Browser.close')
                        except WebSocketException:
                            pass
            finally:
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=4)
    except (OSError, WebSocketException, subprocess.TimeoutExpired) as exc:
        stage = session.phase if session is not None else phase
        if isinstance(exc, ConnectionClosed):
            close = exc.rcvd or exc.sent
            code = close.code if close else 1006
            raise CaptureDisconnected(f'Chromium закрыл соединение на этапе «{stage}» (код {code}).') from exc
        raise ValueError(f'Не удалось получить снимки Chromium. Этап «{stage}», {type(exc).__name__}.') from exc


@dataclass(frozen=True)
class Resource:
    body: bytes | Path
    mime: str
    policy: str = ''

    def payload(self):
        if isinstance(self.body, bytes):
            return self.body
        with self.body.open('rb') as stream:
            return stream.read(MAX_RESOURCE + 1)


@contextmanager
def snapshot_origin(resources):
    remaining = TOTAL_RESOURCES
    guard = Lock()
    over_budget = Event()
    unavailable = Event()

    class Snapshots(BaseHTTPRequestHandler):
        timeout = 3

        def log_message(self, *args):
            pass

        def do_GET(self):
            nonlocal remaining
            if self.headers.get('Host') != address or self.path not in resources:
                self.send_error(404)
                return
            resource = resources[self.path]
            try:
                payload = resource.payload()
            except OSError:
                unavailable.set()
                self.send_error(404)
                return
            with guard:
                allowed = len(payload) <= min(remaining, MAX_RESOURCE)
                if allowed:
                    remaining -= len(payload)
            if not allowed:
                over_budget.set()
                self.send_error(413)
                return
            self.send_response(200)
            self.send_header('Content-Type', resource.mime)
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            if resource.policy:
                self.send_header('Content-Security-Policy', resource.policy)
            self.end_headers()
            try:
                self.wfile.write(payload)
            except ConnectionError:
                pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Snapshots) as server:
        address = f'127.0.0.1:{server.server_port}'
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        worker.start()
        try:
            yield 'http://' + address
            if over_budget.is_set():
                raise ValueError('Размер ресурсов проекта превышает предел захвата.')
            if unavailable.is_set():
                raise ValueError('Файл проекта недоступен для захвата.')
        finally:
            server.shutdown()
            worker.join()


def embedded_document(resource, prefix, resources):
    html = resource.payload().decode()
    remaining = TOTAL_RESOURCES - len(html.encode())
    encoded = {}

    def replace(match):
        nonlocal remaining
        path = match[0]
        if path not in resources:
            return path
        if path not in encoded:
            entry = resources[path]
            payload = entry.payload()
            if len(payload) > MAX_RESOURCE:
                raise ValueError('Размер файла проекта превышает предел захвата.')
            mime = entry.mime.replace('; ', ';')
            encoded[path] = f'data:{mime};base64,' + b64encode(payload).decode('ascii')
        remaining -= len(encoded[path])
        if remaining < 0:
            raise ValueError('Размер ресурсов проекта превышает предел захвата.')
        return encoded[path]

    return re.sub(re.escape(prefix) + r'(?:assets/[a-zA-Z0-9_.-]+|site\.css)', replace, html)


def embedded_capture():
    return os.name == 'nt'


class BrowserSession:
    def __init__(self, socket):
        self.socket = socket
        self.serial = 0
        self.fetch_handler = None
        self.deadline = monotonic() + 24
        self.phase = 'настройка браузера'

    def send(self, method, **parameters):
        self.serial += 1
        self.socket.send(json.dumps({'id': self.serial, 'method': method, 'params': parameters}))
        return self.serial

    def call(self, method, **parameters):
        request = self.send(method, **parameters)
        while True:
            reply = json.loads(self.socket.recv(timeout=max(0, self.deadline - monotonic())))
            # A paused request must be answered even during Page.navigate, before its reply arrives.
            if self.fetch_handler and reply.get('method') == 'Fetch.requestPaused':
                self.fetch_handler(reply['params'])
                continue
            if reply.get('id') == request:
                if 'error' in reply:
                    raise ValueError('Chromium не смог подготовить страницу для снимка.')
                return reply.get('result', {})

    def photograph(self, url, width, height):
        self.phase = 'переход к локальному снимку'
        navigation = self.call('Page.navigate', url=url)
        if navigation.get('errorText') or not navigation.get('loaderId'):
            reason = navigation.get('errorText', '')
            if isinstance(reason, str) and re.fullmatch(r'net::ERR_[A-Z_]+', reason):
                raise ValueError(f'Страница не открылась для захвата. {reason}.')
            raise ValueError('Chromium не начал загрузку документа для захвата.')
        return self.capture_when_ready('[location.href, document.readyState]', [url, 'complete'], width, height)

    def photograph_embedded(self, html, width, height, *, direct=False):
        self.phase = 'загрузка встроенного документа'
        token = token_hex(16)
        marker = 'seo-studio-capture'
        policy = f'<meta http-equiv="Content-Security-Policy" content="{escape(EMBEDDED_POLICY, quote=True)}">'
        head = policy + f'<meta name="{marker}" content="{token}">'
        position = re.match(r'(?is)\s*<!doctype\s+html\s*>', html)
        if position:
            html = html[:position.end()] + head + html[position.end():]
        else:
            html = '<!doctype html>' + head + html
        frame = self.call('Page.getFrameTree')['frameTree']['frame']['id']
        if direct:
            # Install the offline policy before parsing any page content. Use
            # the fragment parser on retry to avoid a second document.write.
            self.phase = 'подготовка изолированного макета'
            self.call('Page.setDocumentContent', frameId=frame, html='<!doctype html>' + policy)
            context = self.call('Page.createIsolatedWorld', frameId=frame,
                                worldName='studio-recovery')['executionContextId']
            self.phase = 'восстановление содержимого макета'
            result = self.call('Runtime.callFunctionOn', executionContextId=context,
                               functionDeclaration="""function(html) {
                                   const parsed = new DOMParser().parseFromString(html, 'text/html');
                                   document.replaceChild(document.adoptNode(parsed.documentElement),
                                                         document.documentElement);
                               }""", arguments=[{'value': html}])
            if 'exceptionDetails' in result:
                raise ValueError('Chromium не восстановил автономную копию для повторного захвата.')
        else:
            self.set_document_content(frame, html)
        return self.capture_when_ready(f'[document.querySelector(\'meta[name="{marker}"]\')?.content, document.readyState]',
                                       [token, 'complete'], width, height)

    def set_document_content(self, frame, html):
        if len(html.encode('utf-8')) <= 64 * 1024:
            self.call('Page.setDocumentContent', frameId=frame, html=html)
            return
        # Keep document data out of single large DevTools messages. Parse once so
        # chunk boundaries cannot split HTML tokens or change stylesheet order.
        context = self.call('Page.createIsolatedWorld', frameId=frame, worldName='studio-capture')['executionContextId']
        parts = self.call('Runtime.evaluate', expression='[]', contextId=context)['result']['objectId']
        self.phase = 'передача частей встроенного документа'
        for start in range(0, len(html), 64 * 1024):
            result = self.call('Runtime.callFunctionOn', objectId=parts,
                               functionDeclaration='function(part) { this.push(part); }',
                               arguments=[{'value': html[start:start + 64 * 1024]}])
            if 'exceptionDetails' in result:
                raise ValueError('Не удалось передать часть документа для снимка.')
        self.phase = 'подготовка встроенной страницы'
        install = ("function() { const html = this.join(''); this.length = 0; "
                   "document.open(); document.write(html); document.close(); }")
        result = self.call('Runtime.callFunctionOn', objectId=parts, functionDeclaration=install)
        if 'exceptionDetails' in result:
            raise ValueError('Не удалось подготовить встроенную страницу для снимка.')

    def capture_when_ready(self, expression, expected, width, height):
        self.phase = 'ожидание документа'
        deadline = monotonic() + 8
        while True:
            state = self.call('Runtime.evaluate', returnByValue=True, expression=expression).get('result', {}).get('value')
            if state == expected:
                break
            if monotonic() >= deadline:
                raise ValueError('Документ Chromium не загрузился для захвата.')
            sleep(0.08)
        self.phase = 'проверка готовности ресурсов'
        deadline = monotonic() + 3
        while True:
            readiness = self.call('Runtime.evaluate', returnByValue=True, expression="""(() => {
                const visible = [...document.images].filter(image => image.currentSrc &&
                    image.getBoundingClientRect().top < innerHeight);
                for (const image of visible) if (!image.complete) image.loading = 'eager';
                return document.fonts.status === 'loaded' && visible.every(image => image.complete);
            })()""")
            if readiness.get('exceptionDetails'):
                raise ValueError('Не удалось проверить ресурсы страницы для снимка.')
            if readiness.get('result', {}).get('value') or monotonic() >= deadline:
                break
            sleep(0.08)
        self.phase = 'захват PNG'
        return self.call('Page.captureScreenshot', format='png', fromSurface=True, captureBeyondViewport=False,
                         clip={'x': 0, 'y': 0, 'width': width, 'height': height, 'scale': 1})['data']


def pixel_difference(original, reconstructed, width, height):
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise ValueError('Для подсчёта различий установите зависимости из requirements-code.txt.') from exc
    pictures = [cv2.imdecode(np.frombuffer(b64decode(data, validate=True), dtype=np.uint8), cv2.IMREAD_COLOR)
                for data in (original, reconstructed)]
    if any(image is None or image.shape != (height, width, 3) for image in pictures):
        raise ValueError('Полученный PNG не соответствует выбранному профилю.')
    pixels = cv2.absdiff(*pictures)
    maximum = pixels.max(axis=2)
    return {'different': int(np.count_nonzero(maximum)), 'total': width * height,
            'above16': int(np.count_nonzero(maximum > 16)), 'mean': round(float(pixels.mean()), 3)}


@contextmanager
def snapshot_session(program, width, height, *, software=False):
    flags = ('--disable-gpu',) if software else ()
    with isolated_chromium(program, extra_flags=flags) as browser:
        browser.call('Page.enable')
        browser.call('Emulation.setScriptExecutionDisabled', value=True)
        browser.call('Emulation.setEmulatedMedia', features=[{'name': 'prefers-reduced-motion', 'value': 'reduce'}])
        browser.call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=1, mobile=False)
        yield browser


def embedded_pair(program, documents, width, height):
    images = []
    for software in (False, True):
        try:
            with snapshot_session(program, width, height, software=software) as browser:
                for document in documents[len(images):]:
                    images.append(browser.photograph_embedded(document, width, height, direct=software))
            return images
        except CaptureDisconnected as exc:
            if len(images) == len(documents):
                return images
            if software:
                label = 'исходной' if not images else 'реконструированной'
                raise ValueError(f'Повторный захват {label} страницы прерван. {exc}') from exc


def take_pair(source, source_policy, project, directory, width):
    if type(width) is not int or width not in PROFILES:
        raise ValueError('Выберите поддерживаемый профиль снимков.')
    program = browser_program()
    if not program:
        raise ValueError('Для автоматических снимков установите Chromium, Chrome или Microsoft Edge.')
    if not WORKER.acquire(blocking=False):
        raise ValueError('Дождитесь завершения другого захвата.')
    try:
        height = PROFILES[width]
        prefix, resources = project_resources(project, directory)
        resources[prefix+'source'] = Resource(source, 'text/html; charset=utf-8', source_policy)
        if embedded_capture():
            documents = (source.decode(), embedded_document(resources[prefix + 'project'], prefix, resources))
            original, reconstructed = embedded_pair(program, documents, width, height)
        else:
            with snapshot_session(program, width, height) as browser, snapshot_origin(resources) as origin:
                original = browser.photograph(origin + prefix + 'source', width, height)
                reconstructed = browser.photograph(origin + prefix + 'project', width, height)
        return dict(original=original, reconstructed=reconstructed, width=width, height=height,
                    difference=pixel_difference(original, reconstructed, width, height))
    finally:
        WORKER.release()


def project_resources(project, directory, slug=''):
    prefix = f'/{token_hex(16)}/'
    html, assets = render(project, directory, preview=True, preview_resources=prefix, slug=slug)
    resources = {prefix + 'project': Resource(html.encode(), 'text/html; charset=utf-8', REBUILT_POLICY),
                 prefix + 'site.css': Resource(WEB / 'site.css', 'text/css; charset=utf-8')}
    for asset in assets:
        mime = content_type(asset)
        if mime.startswith(('image/', 'font/')):
            resources[prefix + 'assets/' + asset.name] = Resource(asset, mime)
    return prefix, resources


def take_project(project, directory, slug, width):
    program = browser_program()
    if not program:
        raise ValueError('Для снимков установите Chromium, Chrome или Microsoft Edge.')
    if type(width) is not int or width not in PROFILES:
        raise ValueError('Выберите поддерживаемый размер страницы.')
    if not WORKER.acquire(blocking=False):
        raise ValueError('Другой снимок ещё не готов.')
    try:
        height = PROFILES[width]
        prefix, resources = project_resources(project, directory, slug)
        if embedded_capture():
            document = embedded_document(resources[prefix+'project'], prefix, resources)
            return embedded_pair(program, [document], width, height)[0]
        with snapshot_session(program, width, height) as browser, snapshot_origin(resources) as origin:
            return browser.photograph(origin+prefix+'project', width, height)
    finally:
        WORKER.release()
