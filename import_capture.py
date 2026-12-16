"""Prepare an inert snapshot for computed-style capture in the editor's Chromium."""
from base64 import b64encode
from collections import Counter
from dataclasses import dataclass, field
from html import escape
from html.parser import HTMLParser
import re
from secrets import token_hex
from threading import Lock
from time import monotonic
from urllib.parse import urljoin

import importer
import components
import import_dynamic
from import_media import picture_image
from import_styles import probe_key
from render import asset_path
from responsive import DEVICES, QUERIES

SNAPSHOT_TTL = 600
CSS_LIMIT = 128 * 1024
CSS_COUNT = 16
CSS_DOWNLOAD_BUDGET = 512 * 1024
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
SECTION_TAGS = {'section', 'article', 'aside', 'header', 'footer', 'nav', 'div', 'figure'}
PROBES = {'body', 'main', 'p', 'figcaption', *SECTION_TAGS, *importer.HEADINGS}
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


@dataclass(frozen=True)
class SourceSection:
    line: int
    column: int
    start: int
    end: int

    def extract(self, html):
        # Padding keeps the measurement keys aligned with their positions in the source.
        return '\n' * (self.line - 1) + ' ' * self.column + html[self.start:self.end]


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
    def __init__(self, source, approved, html=None):
        super().__init__(convert_charrefs=True)
        self.fragments = ['<!doctype html>']
        self.skip = []
        self.probes = {'document-body'}
        self.sheet = None
        self.inline = []
        self.missing_css = 0
        self.source = source
        self.approved = approved
        self.picture = None
        self.embedded = 0
        self.html = html
        self.lines = [0] + [match.end() for match in re.finditer('\n', html)] if html is not None else []
        self.open_sections = []
        self.open_tags = Counter()
        self.sections = {}

    def track_section(self, tag, key):
        self.open_sections.append((tag, key, self.getpos()))
        self.open_tags[tag] += 1

    def finish_section(self, tag):
        if not self.open_tags[tag]:
            return
        while True:
            current, key, (line, column) = self.open_sections.pop()
            self.open_tags[current] -= 1
            if current == tag:
                break
        if key:
            end_line, end_column = self.getpos()
            start = self.lines[line - 1] + column
            end = self.html.find('>', self.lines[end_line - 1] + end_column)
            if end >= start:
                self.sections[key] = SourceSection(line, column, start, end + 1)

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
        brand = self.open_tags['header'] and (tag == 'small' or tag == 'a' and importer.brand_link(attrs))
        probe = tag in PROBES or brand or tag == 'a' and importer.action_link(attrs)
        key = probe_key(self.getpos()) if probe and len(self.probes) < NODE_LIMIT else ''
        if key:
            allowed['data-studio-probe'] = key
            if tag == 'body':
                self.probes.discard('document-body')
            self.probes.add(key)
        if self.html is not None and tag in SECTION_TAGS:
            self.track_section(tag, key)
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
        if self.html is not None and tag in SECTION_TAGS:
            self.finish_section(tag)
        if tag in TAGS and tag not in VOID:
            self.fragments.append(f'</{tag}>')

    def handle_data(self, data):
        if self.sheet is not None:
            self.inline.append(data)
        elif not self.skip:
            self.fragments.append(escape(data, quote=False))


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


def snapshot(html, source, approved=None, *, sections=None):
    parser = SnapshotHTML(source, approved or {}, html if sections is not None else None)
    parser.feed(html)
    parser.close()
    if sections is not None:
        sections.update(parser.sections)
    output = []
    fetched = 0
    loaded = 0
    remaining_bytes = CSS_DOWNLOAD_BUDGET
    sheets = {}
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
                if not source or importer.origin(url) != importer.origin(source):
                    raise ValueError('Stylesheet outside the source origin.')
                if loaded >= CSS_COUNT:
                    raise ValueError('Too many stylesheet references.')
                if url not in sheets:
                    if fetched >= CSS_COUNT or remaining <= 0 or remaining_bytes <= 0:
                        raise ValueError('Stylesheet outside the snapshot budget.')
                    fetched += 1
                    limit = min(CSS_LIMIT, remaining_bytes)
                    try:
                        payload, _, encoding = importer.fetch_resource(url, {'text/css'}, limit,
                                                                       time_limit=min(4, remaining), same_origin=True)
                    except ValueError:
                        # A rejected response may already have consumed its entire allowance.
                        remaining_bytes -= limit
                        sheets[url] = None
                        raise
                    remaining_bytes -= len(payload)
                    try:
                        sheets[url] = payload.decode(encoding, errors='replace').encode()
                    except LookupError:
                        sheets[url] = payload.decode('utf-8', errors='replace').encode()
                css = sheets[url]
                if css is None:
                    raise ValueError('Stylesheet unavailable.')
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
    sections: dict
    loaded: int
    skipped: int
    deadline: float
    claimed: bool = False
    project: tuple[str, int] | None = None
    groups: dict = field(default_factory=dict)
    dynamic_scripts: int = 0
    dynamic_warnings: list[str] = field(default_factory=list)

    def prepare_group(self, directory, section, profiles):
        if not isinstance(section, str) or section not in self.sections:
            raise KeyError('Выбранная секция отсутствует в исходном макете.')
        report = {}
        fragment = self.sections[section].extract(self.html)
        project = importer.from_html(fragment, self.source, directory if self.options['images'] else None,
                                    self.options['gallery'], report, computed=profiles, component=True)
        report['warnings'].extend(self.dynamic_warnings)
        return components.normalize(project), report

    def prepare_project(self, directory, profiles):
        report = {}
        project = importer.import_page(
            self.html, self.source, self.observation,
            directory if self.options['images'] else None, self.options['gallery'], report,
            favicon_assets=directory if self.options['favicon'] else None, computed=profiles,
            image_cache=self.media, freeze_images=True)
        report.update(captured_profiles=len(profiles), captured_stylesheets=self.loaded)
        if self.skipped:
            report['warnings'].append(f'Таблиц стилей пропущено или недоступно: {self.skipped}.')
        if self.dynamic_scripts:
            report['dynamic_scripts'] = self.dynamic_scripts
        report['warnings'].extend(self.dynamic_warnings)
        report['warnings'].append('В исходном макете отключены скрипты, внешние шрифты и незагруженные изображения.')
        return project, report


def load_source(data, html_file=None):
    if html_file is not None:
        return importer.decode_html_file(html_file), '', {}
    return importer.load_page(data.get('url'))


def prepare_capture(data, directory, html, source, observation):
    dynamic_scripts, dynamic_warnings = 0, []
    if data.get('render_dynamic') is True:
        html, dynamic_scripts, dynamic_warnings = import_dynamic.restore(html, source)
    gallery = data.get('include_gallery') is True
    options = dict(images=gallery or data.get('include_image') is True, gallery=gallery,
                   favicon=data.get('include_favicon') is True)
    media = {}
    if options['images'] and directory is not None and data.get('block_import') is not True:
        importer.import_page(html, source, observation, directory, gallery, image_cache=media)
    sections = {}
    document, probes, loaded, skipped = snapshot(html, source, local_images(media, directory), sections=sections)
    return Capture(html, source, observation, options, media, document, probes, sections, loaded, skipped,
                   monotonic() + SNAPSHOT_TTL, dynamic_scripts=dynamic_scripts, dynamic_warnings=dynamic_warnings)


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
            capture = prepare_capture(data, directory, *load_source(data, html_file))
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
            project, report = entry.prepare_project(store.assets, profiles)
            result = dict(store.create(project), import_report=report)
        except Exception:
            with self.lock:
                entry.claimed = False
            raise
        with self.lock:
            entry.project = result['id'], result['revision']
        return result

    def prepare_group(self, directory, request):
        capture = self.get(request.get('token'))
        profiles = validate_measurements(request.get('styles'), capture.probes)
        content, report = capture.prepare_group(directory, request.get('section'), profiles)
        ident = token_hex(16)
        with self.lock:
            if len(capture.groups) >= 4:
                capture.groups.pop(next(iter(capture.groups)))
            capture.groups[ident] = content
        return {'draft': ident, 'report': report,
                'blocks': [{'kind': block['kind'], 'title': block['title']} for block in content['blocks']]}

    def prepared_group(self, request):
        capture = self.get(request.get('token'))
        ident = request.get('draft')
        if not isinstance(ident, str) or ident not in capture.groups:
            raise KeyError('Подготовленный компонент недоступен.')
        return capture.groups[ident]


def validate_measurements(measurements, probes):
    if not isinstance(measurements, dict) or set(measurements) != set(DEVICES):
        raise ValueError('Для импорта нужны измерения трёх размеров экрана.')
    for profile in measurements.values():
        if not isinstance(profile, dict) or set(profile) - probes:
            raise ValueError('Снимок содержит неизвестный элемент.')
        if any(not isinstance(style, str) or len(style) > 1500 for style in profile.values()):
            raise ValueError('Некорректные вычисленные стили.')
    return measurements
