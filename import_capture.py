"""Prepare an inert snapshot for computed-style capture in the editor's Chromium."""
from base64 import b64encode
from dataclasses import dataclass
from html import escape
from html.parser import HTMLParser
import re
from secrets import token_hex
from threading import Lock
from time import monotonic
from urllib.parse import urljoin, urlsplit

import importer
from import_media import picture_image
from import_styles import probe_key
from render import asset_path
from responsive import DEVICES, QUERIES

SNAPSHOT_TTL = 600
CSS_LIMIT = 128 * 1024
CSS_COUNT = 4
NODE_LIMIT = 240
IMAGE_BUDGET = 2 * 1024 * 1024
IMAGE_MIME = {'.png': 'image/png', '.jpg': 'image/jpeg', '.webp': 'image/webp', '.avif': 'image/avif'}
VOID = {'br', 'hr', 'img', 'wbr', 'col'}
TAGS = {
    'html', 'head', 'body', 'main', 'div', 'section', 'article', 'aside', 'header', 'footer', 'nav',
    'p', 'strong', 'b', 'em', 'i', 'u', 'small', 'span', 'code', 'pre', 'mark', 'sub', 'sup',
    'blockquote', 'dl', 'dt', 'dd', 'ul', 'ol', 'li', 'a', 'button', 'figure', 'figcaption',
    'details', 'summary', 'table', 'thead', 'tbody', 'tfoot', 'td', 'th', 'tr', 'caption', 'colgroup', 'picture',
    *importer.HEADINGS, *VOID,
}
OMIT = {'title', 'script', 'iframe', 'object', 'form', 'svg', 'math', 'template', 'noscript', 'audio', 'video', 'canvas'}
PROBES = {'body', 'section', 'article', 'div', 'p', 'figcaption', *importer.HEADINGS}
ATTRIBUTES = {'id', 'class', 'style', 'lang', 'dir', 'role', 'alt', 'width', 'height', 'colspan',
              'rowspan', 'scope', 'hidden', 'open', 'data-theme', 'data-state', 'data-layout'}
CAPTURE_POLICY = ("default-src 'none'; style-src 'unsafe-inline' data:; img-src data:; form-action 'none'; base-uri 'none'; "
                  "frame-ancestors 'self'; sandbox allow-same-origin")
GROUP_RULES = {'media', 'supports', 'layer', 'container', 'scope'}
RESOURCE_FUNCTIONS = {'url', 'src', 'image', 'image-set', '-webkit-image-set'}


@dataclass(frozen=True)
class Sheet:
    url: str = ''
    media: str = ''
    text: str = ''


def has_resource(tokens):
    for token in tokens:
        if token.type in {'url', 'bad-url'}:
            return True
        if token.type == 'function':
            if token.lower_name in RESOURCE_FUNCTIONS or has_resource(token.arguments):
                return True
        elif hasattr(token, 'content') and has_resource(token.content):
            return True
    return False


def inert_css(text, inline=False):
    try:
        import tinycss2
    except ImportError as exc:
        raise ValueError('Для браузерного импорта установите зависимости из requirements-code.txt.') from exc

    def write_rules(rules, depth=0):
        if depth >= 12:
            return ''
        output = []
        for rule in rules:
            if rule.type == 'declaration':
                if (not rule.lower_name.startswith(('animation', 'transition'))
                        and not has_resource(rule.value)):
                    output.append(tinycss2.serialize([rule]))
                continue
            if rule.type == 'qualified-rule':
                selector = tinycss2.serialize(rule.prelude)
            elif rule.type == 'at-rule' and rule.lower_at_keyword in GROUP_RULES:
                selector = '@' + rule.lower_at_keyword + tinycss2.serialize(rule.prelude)
                if rule.content is None:
                    if rule.lower_at_keyword == 'layer':
                        output.append(selector + ';')
                    continue
            else:
                continue
            inner = tinycss2.parse_blocks_contents(rule.content, skip_comments=True, skip_whitespace=True)
            output.append(selector + '{' + write_rules(inner, depth + 1) + '}')
        return ''.join(output)

    try:
        parse = tinycss2.parse_declaration_list if inline else tinycss2.parse_stylesheet
        return write_rules(parse(text, skip_comments=True, skip_whitespace=True))
    except RecursionError:
        return ''



class SnapshotHTML(HTMLParser):
    def __init__(self, source, approved):
        super().__init__(convert_charrefs=True)
        self.fragments = ['<!doctype html>']
        self.skip = []
        self.probes = set()
        self.sheet = None
        self.inline = []
        self.missing_css = 0
        self.source = source
        self.approved = approved
        self.picture = None
        self.embedded = 0

    def embed(self, data):
        if self.embedded + len(data) > IMAGE_BUDGET:
            return ''
        self.embedded += len(data)
        return data

    def present_image(self, attrs):
        image = picture_image(self.source, attrs, self.picture or ())
        if not image:
            return '', []
        variants = {device: self.approved.get(url, '') for device, url in image.variants.items()}
        approved = self.approved.get(image.url, '') or next((value for value in variants.values() if value), '')
        data = self.embed(approved)
        if not data:
            return '', []
        return data, [f'<source media="{QUERIES[device]}" srcset="{payload}">'
                      for device, candidate in variants.items()
                      if candidate and candidate != data and (payload := self.embed(candidate))]

    def handle_starttag(self, tag, attributes):
        if self.sheet is not None:
            return
        if tag in OMIT:
            self.skip.append(tag)
        if self.skip:
            return
        attrs = dict(attributes)
        if tag == 'picture':
            self.picture = []
        if tag == 'source' and self.picture is not None and len(self.picture) < 8:
            query, kind, srcset = (attrs.get(key) or '' for key in ('media', 'type', 'srcset'))
            srcset = srcset or attrs.get('data-srcset') or ''
            if len(query) <= 300 and srcset:
                self.picture.append((query, kind.strip().lower(), srcset[:8000]))
            return
        if tag == 'style':
            self.sheet = (attrs.get('media') or '')[:300]
            self.inline = []
            return
        if tag == 'link' and 'stylesheet' in (attrs.get('rel') or '').lower().split():
            if href := (attrs.get('href') or '')[:2000]:
                self.fragments.append(Sheet(url=href, media=(attrs.get('media') or '')[:300]))
            return
        if tag not in TAGS:
            return
        allowed = {key: (value or '')[:4096] for key, value in attrs.items() if key in ATTRIBUTES}
        if allowed.get('style'):
            allowed['style'] = inert_css(allowed['style'], inline=True)
        if tag == 'a' and attrs.get('href'):
            allowed['href'] = '#'
        if tag == 'button':
            allowed['type'] = 'button'
        if tag in PROBES and len(self.probes) < NODE_LIMIT:
            key = probe_key(self.getpos())
            allowed['data-studio-probe'] = key
            self.probes.add(key)
        sources = []
        if tag == 'img' and self.approved:
            data, sources = self.present_image(attrs)
            if data:
                allowed['src'] = data
        wrap = sources and self.picture is None
        if wrap:
            self.fragments.append('<picture>')
        self.fragments.extend(sources)
        attributes_text = ''.join(f' {key}="{escape(value, quote=True)}"' for key, value in allowed.items())
        self.fragments.append(f'<{tag}{attributes_text}>')
        if wrap:
            self.fragments.append('</picture>')

    def handle_endtag(self, tag):
        if self.sheet is not None:
            if tag == 'style':
                self.fragments.append(Sheet(media=self.sheet, text=''.join(self.inline)))
                self.sheet = None
                self.inline = []
            return
        if self.skip:
            if self.skip[-1] == tag:
                self.skip.pop()
            return
        if tag == 'picture':
            self.picture = None
        if tag in TAGS and tag not in VOID:
            self.fragments.append(f'</{tag}>')

    def handle_data(self, data):
        if self.sheet is not None:
            self.inline.append(data)
        elif not self.skip:
            self.fragments.append(escape(data, quote=False))


def origin(url):
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == 'https' else 80)


def local_images(cache, directory):
    approved = {}
    encoded = {}
    remaining = IMAGE_BUDGET
    for url, filename in cache.items():
        if not filename:
            continue
        if filename not in encoded:
            asset = asset_path(filename, directory)
            if asset is None or asset.suffix not in IMAGE_MIME or asset.stat().st_size * 4 // 3 > remaining:
                continue
            with asset.open('rb') as stream:
                data = b64encode(stream.read(remaining * 3 // 4 + 1)).decode('ascii')
            if len(data) > remaining:
                continue
            encoded[filename] = f'data:{IMAGE_MIME[asset.suffix]};base64,{data}'
            remaining -= len(data)
        approved[url] = encoded[filename]
    return approved


def snapshot(html, source, approved=None):
    parser = SnapshotHTML(source, approved or {})
    parser.feed(html)
    parser.close()
    output = []
    fetched = 0
    loaded = 0
    deadline = monotonic() + 12
    for fragment in parser.fragments:
        if isinstance(fragment, str):
            output.append(fragment)
            continue
        css = fragment.text.encode()
        if fragment.url:
            remaining = deadline - monotonic()
            try:
                url = urljoin(source, fragment.url)
                if not source or origin(url) != origin(source) or fetched >= CSS_COUNT or remaining <= 0:
                    raise ValueError('Stylesheet outside the snapshot budget.')
                fetched += 1
                payload, _, encoding = importer.fetch_resource(url, {'text/css'}, CSS_LIMIT,
                                                               time_limit=min(4, remaining), same_origin=True)
                try:
                    css = payload.decode(encoding, errors='replace').encode()
                except LookupError:
                    css = payload.decode('utf-8', errors='replace').encode()
                loaded += 1
            except ValueError:
                parser.missing_css += 1
                continue
        if len(css) > CSS_LIMIT:
            parser.missing_css += 1
            continue
        css = inert_css(css.decode()).encode()
        media = f' media="{escape(fragment.media, quote=True)}"' if fragment.media else ''
        output.append(f'<link rel="stylesheet"{media} href="data:text/css;base64,{b64encode(css).decode("ascii")}">')
    return ''.join(output).encode(), parser.probes, loaded, parser.missing_css


@dataclass
class Capture:
    html: str
    source: str
    observation: dict
    options: dict
    media: dict
    document: bytes
    probes: set
    loaded: int
    skipped: int
    deadline: float
    claimed: bool = False
    project: tuple[str, int] | None = None

    def create_project(self, store, profiles):
        directory = store.assets
        report = {}
        project = importer.import_page(
            self.html, self.source, self.observation,
            directory if self.options['images'] else None, self.options['gallery'], report,
            favicon_assets=directory if self.options['favicon'] else None, computed=profiles,
            image_cache=self.media, freeze_images=True)
        report.update(captured_profiles=len(profiles), captured_stylesheets=self.loaded)
        if self.skipped:
            report['warnings'].append(f'Таблиц стилей пропущено или недоступно: {self.skipped}.')
        report['warnings'].append('В исходном макете отключены скрипты, внешние шрифты и незагруженные изображения.')
        return dict(store.create(project), import_report=report)


class Captures:
    def __init__(self):
        self.entries = {}
        self.lock = Lock()
        self.active = 0

    def start(self, data, directory=None, *, html_file=None):
        with self.lock:
            self.entries = {key: entry for key, entry in self.entries.items() if entry.deadline > monotonic()}
            if self.active >= 2:
                raise ValueError('Дождитесь завершения подготовки другого исходного макета.')
            self.active += 1
        try:
            if html_file is not None:
                html, source, observation = importer.decode_html_file(html_file), '', {}
            else:
                html, source, observation = importer.load_page(data.get('url'))
            gallery = data.get('include_gallery') is True
            options = dict(images=gallery or data.get('include_image') is True, gallery=gallery,
                           favicon=data.get('include_favicon') is True)
            media = {}
            if options['images'] and directory is not None:
                importer.import_page(html, source, observation, directory, gallery, image_cache=media)
            document, probes, loaded, skipped = snapshot(html, source, local_images(media, directory))
            capture = Capture(html, source, observation, options, media, document, probes, loaded, skipped,
                              monotonic() + SNAPSHOT_TTL)
            token = token_hex(16)
            with self.lock:
                if len(self.entries) >= 4:
                    self.entries.pop(next(iter(self.entries)))
                self.entries[token] = capture
            return token
        finally:
            with self.lock:
                self.active -= 1

    def get(self, token):
        if not isinstance(token, str) or not re.fullmatch(r'[a-f0-9]{32}', token):
            raise KeyError('Исходный макет недоступен.')
        entry = self.entries.get(token)
        if not entry or entry.deadline <= monotonic():
            raise KeyError('Время доступа к исходному макету истекло.')
        return entry

    def finish(self, store, token, measurements):
        with self.lock:
            entry = self.get(token)
            if entry.claimed:
                raise ValueError('Этот исходный макет уже импортирован.')
            profiles = validate_measurements(measurements, entry.probes)
            entry.claimed = True
        try:
            result = entry.create_project(store, profiles)
        except Exception:
            with self.lock:
                entry.claimed = False
            raise
        with self.lock:
            entry.project = result['id'], result['revision']
        return result


def validate_measurements(measurements, probes):
    if not isinstance(measurements, dict) or set(measurements) != set(DEVICES):
        raise ValueError('Для импорта нужны измерения трёх размеров экрана.')
    for profile in measurements.values():
        if not isinstance(profile, dict) or set(profile) - probes:
            raise ValueError('Снимок содержит неизвестный элемент.')
        if any(not isinstance(style, str) or len(style) > 1500 for style in profile.values()):
            raise ValueError('Некорректные вычисленные стили.')
    return measurements
