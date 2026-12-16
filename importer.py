"""Import a public HTML document as editable blocks."""
from dataclasses import dataclass
from hashlib import sha256
from html import escape
from html.parser import HTMLParser
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from ipaddress import ip_address
import re
import socket
import ssl
from time import monotonic
from urllib.parse import quote, unquote, urldefrag, urljoin, urlsplit
from uuid import uuid4

from backup import media_type, write_asset
from block_catalog import MAX_CONTAINER_DEPTH, shared_container_depth
from block_markup import table_body, table_cell_attributes, table_rows
from import_media import IMAGE_TYPES, Image, image_url, picture_image
from import_styles import (box_appearance, brand_style, container_appearance, copy_layout, declarations, hero_action, nested_box,
                           overline_style, page_appearance, panel_style,
                           pixels, probe_key, split_typography, text_appearance)
from presets import block, project
from render import HEX, LANG, external
from responsive import DEVICES

MAX_BYTES = 1_500_000
HTML_TYPES = {'text/html', 'application/xhtml+xml'}
ICON_LIMIT = 256 * 1024
SKIP = {'script', 'style', 'template', 'noscript', 'svg', 'iframe', 'head', 'form', 'object'}
HEADING_CONTAINERS = {'section', 'article'}
LAYOUT_CONTAINERS = HEADING_CONTAINERS | {'div', 'main', 'header', 'footer', 'aside', 'figure'}
HEADINGS = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
BLOCKS = {*HEADINGS, 'p', 'li', 'blockquote', 'summary', 'figcaption'}


class RedirectOutsideOrigin(ValueError):
    pass


def origin(url):
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == 'https' else 80)


@dataclass(frozen=True)
class Section:
    tag: str
    appearance: dict
    path: tuple
    serial: int
    owns_layout: bool


def resolve_public(host, port):
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not addresses:
        raise ValueError('Не удалось определить публичный IP-адрес сайта.')
    for family, _, _, _, endpoint in addresses:
        address = ip_address(endpoint[0].split('%')[0])
        if not address.is_global or address.is_multicast or address.is_reserved:
            raise ValueError('Разрешены только публичные IP-адреса.')
    return addresses[0][4][0]

def fetch_resource(url, allowed_types, limit, time_limit=20, observation=None, *, status_chain=None, same_origin=False):
    """Fetch a public resource. A None media type set returns after the response headers."""
    deadline = monotonic() + time_limit
    accept = '*/*' if allowed_types is None else ','.join(sorted(allowed_types))
    for _ in range(5):
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == 'https' else 80)
        if not external(url) or port != (443 if parts.scheme == 'https' else 80):
            raise ValueError('Введите публичный HTTP(S)-адрес со стандартным портом.')
        try:
            host = parts.hostname.encode('idna').decode('ascii')
            endpoint = resolve_public(host, port)
            timeout = min(5, deadline - monotonic())
            if timeout <= 0:
                raise TimeoutError
            connection = (HTTPSConnection(host, port, timeout=timeout, context=ssl.create_default_context())
                          if parts.scheme == 'https' else HTTPConnection(host, port, timeout=timeout))
            # Retain the hostname for TLS verification while connecting to the validated IP.
            connection._create_connection = lambda _address, wait, source=None: socket.create_connection(
                (endpoint, port), wait, source)
            try:
                track_certificates = observation is not None and 'certificates' in observation
                certificate = {}
                if track_certificates and parts.scheme == 'https':
                    certificates = observation['certificates']
                    try:
                        connection.connect()
                    except ssl.SSLCertVerificationError as exc:
                        certificates[host] = {'verify_code': getattr(exc, 'verify_code', 0)}
                        observation.update(url=url, status=None, headers_ms=None, expires=None)
                        raise
                    certificate = connection.sock.getpeercert()
                    certificates[host] = {'expires': certificate.get('notAfter')}
                path = quote(parts.path or '/', safe="/:@%+;,=-._~!()*'")
                if parts.query:
                    path += '?' + quote(parts.query, safe="/?:@%+;,=&-._~!()*'")
                connection.request('GET', path, headers={'Accept': accept,
                                                         'User-Agent': 'SEOHubStudio/1'})
                if not track_certificates and observation is not None and isinstance(connection.sock, ssl.SSLSocket):
                    certificate = connection.sock.getpeercert()
                # Slow HTML responses can spend the remainder of the request
                # budget waiting for headers, independently of the connect timeout.
                if allowed_types == HTML_TYPES and connection.sock is not None:
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise TimeoutError
                    connection.sock.settimeout(min(remaining, 15))
                response = connection.getresponse()
                if allowed_types == HTML_TYPES and connection.sock is not None:
                    connection.sock.settimeout(timeout)
                if status_chain is not None:
                    status_chain.append(response.status)
                if observation is not None:
                    observation.update(url=url, status=response.status, headers_ms=round((time_limit - deadline + monotonic()) * 1000),
                                       expires=certificate.get('notAfter'),
                                       robots=', '.join(response.headers.get_all('X-Robots-Tag') or [])[:500],
                                       language=', '.join(response.headers.get_all('Content-Language') or [])[:200])
                if response.status in {301, 302, 303, 307, 308}:
                    location = response.getheader('Location')
                    if not location:
                        raise ValueError('Сайт прислал перенаправление без адреса.')
                    redirected = urljoin(url, location)
                    if same_origin:
                        next_parts = urlsplit(redirected)
                        next_port = next_parts.port or (443 if next_parts.scheme == 'https' else 80)
                        if (next_parts.scheme, next_parts.hostname, next_port) != (parts.scheme, parts.hostname, port):
                            raise RedirectOutsideOrigin('Ответ перенаправляет на другой сайт.')
                    url = redirected
                    continue
                if allowed_types is None:
                    return b'', url, 'utf-8'
                if response.status != 200:
                    raise ValueError(f'Сайт ответил HTTP {response.status}.')
                content_type = response.getheader('Content-Type', '')
                if content_type.split(';', 1)[0].strip().lower() not in allowed_types:
                    raise ValueError('Сайт вернул неподдерживаемый тип файла.')
                payload = bytearray()
                while True:
                    if monotonic() >= deadline:
                        raise TimeoutError
                    chunk = response.read1(32768)
                    if not chunk:
                        break
                    payload.extend(chunk)
                    if len(payload) > limit:
                        raise ValueError('Размер файла превышает ограничение импорта.')
                return bytes(payload), url, response.headers.get_content_charset() or 'utf-8'
            finally:
                connection.close()
        except socket.gaierror as exc:
            raise ValueError('DNS не смог определить адрес сайта.') from exc
        except TimeoutError as exc:
            raise ValueError('Истекло время ожидания ответа сайта.') from exc
        except ssl.SSLCertVerificationError as exc:
            raise ValueError('Не удалось подтвердить сертификат HTTPS сайта.') from exc
        except (OSError, HTTPException, UnicodeError) as exc:
            raise ValueError('Не удалось загрузить страницу. Проверьте адрес и подключение.') from exc
    raise ValueError('Слишком много перенаправлений.')

def detect_noindex(value):
    return bool(re.search(r'(?:^|[\s,:;])(?:noindex|none)(?:$|[\s,;])', value, re.IGNORECASE))


def fetch_html(url, observation=None):
    payload, source, encoding = fetch_resource(url, HTML_TYPES, MAX_BYTES, observation=observation)
    try:
        return payload.decode(encoding, errors='replace'), source
    except (LookupError, UnicodeError):
        return payload.decode('utf-8', errors='replace'), source

def source_language(value):
    languages = set()
    for entry in value.split(','):
        language, *subtags = entry.strip().replace('_', '-').lower().split('-')
        normalized = '-'.join([language, *(part.title() if len(part) == 4 and part.isalpha()
                                            else part.upper() if len(part) == 2 else part for part in subtags)])
        if not LANG.fullmatch(normalized):
            return ''
        languages.add(normalized)
    return next(iter(languages)) if len(languages) == 1 else ''


def action_link(attrs):
    classes = (attrs.get('class') or '').lower().split()
    return (attrs.get('role') or '').lower() == 'button' or any(
        name in {'btn', 'button', 'cta', 'wp-block-button__link', 'elementor-button'} for name in classes)


def brand_link(attrs):
    classes = (attrs.get('class') or '').lower()
    return bool(re.search(r'(?:^|[ _-])(brand|logo)(?:[ _-]|$)', classes)
                or 'home' in (attrs.get('rel') or '').lower().split())


def separate_containers(blocks, start, layouts):
    """A top-level hero interrupts a container. Give its continuation independent IDs."""
    if start <= 0 or start >= len(blocks):
        return
    left = blocks[start - 1].get('containers', [])
    right = blocks[start].get('containers', [])
    shared = shared_container_depth(left, right)
    if not shared:
        return
    remap = {key: uuid4().hex for key in right[:shared]}
    for key, copy in remap.items():
        if key in layouts:
            layouts[copy] = {device: params.copy() for device, params in layouts[key].items()}
    for row in blocks[start:]:
        if 'containers' in row:
            row['containers'] = [remap.get(key, key) for key in row['containers']]


class Document(HTMLParser):
    def __init__(self, computed=None):
        super().__init__(convert_charrefs=True)
        self.lang = ''
        self.meta_language = ''
        self.locale = ''
        self.title = ''
        self.description = ''
        self.accent = '#8b5cf6'
        self.background = '#101827'
        self.theme = {}
        self.computed = computed or {}
        self.in_title = False
        self.in_body = False
        self.hidden = []
        self.current = None
        self.current_id = ''
        self.current_appearance = ({}, {})
        self.heading_ids = {}
        self.heading_containers = []
        self.pending_container_ids = []
        self.pending_text_ids = []
        self.text_ids = {}
        self.header_profile = {}
        self.header_caption = ''
        self.header_tagline = ''
        self.brand_profiles = {}
        self.tagline_profiles = {}
        self.tagline_start = self.tagline_end = None
        self.header_link = False
        self.intro = None
        self.lead_profiles = {}
        self.preceding_content = False
        self.overlines = {}
        self.action_profiles = {}
        self.current_action = None
        self.navigation_depth = 0
        self.content = []
        self.rows = []
        self.appearances = {}
        self.placements = {}
        self.container_layouts = {}
        self.sections_seen = 0
        self.social = {'og': {}, 'twitter': {}}
        self.source_noindex = False
        self.images = []
        self.picture = None
        self.icons = []
        self.links = []
        self.link_href = ''
        self.link_kind = 'reference'
        self.link_label = ''
        self.link_text = []
        self.lists = []
        self.details_depth = 0
        self.in_summary = False
        self.summary = []
        self.answer = []
        self.table_depth = 0
        self.table = []
        self.table_row = []
        self.table_cell = None
        self.table_nested = False
        self.omitted = set()

    def append_row(self, tag, value):
        if self.heading_containers:
            section = self.heading_containers[-1]
            if section.path:
                child = ('row', len(self.rows)) if section.owns_layout else ('section', section.serial)
                self.placements[len(self.rows)] = section.path, child
        self.rows.append((tag, value))

    def apply_page_appearance(self, key, style):
        self.background, self.theme = page_appearance(self.computed.get('desktop', {}).get(key, style), self.background)
        profiles = {}
        for device in ('mobile', 'tablet'):
            measurement = self.computed.get(device, {}).get(key)
            if measurement is None:
                continue
            background, theme = page_appearance(measurement, self.background)
            palette = {key: theme[key] for key in ('text_color', 'paragraph_color')
                       if key in theme and theme[key] != self.theme.get(key)}
            if background != self.background:
                palette['background_color'] = background
            if palette:
                profiles[device] = palette
        if profiles:
            self.theme['device_colors'] = profiles

    def measured(self, device, default):
        return self.computed.get(device, {}).get(probe_key(self.getpos()), default)

    def profile_settings(self, style, extract):
        original = extract(style) if style else {}
        settings = {}
        for device in DEVICES:
            measurement = self.measured(device, None)
            values = original if measurement is None else extract(measurement)
            if values:
                settings[device] = values
        return settings

    def start_table(self, tag, attrs):
        if tag == 'table':
            if not self.table_depth:
                self.finish()
                self.table = []
                self.table_row = []
                self.table_cell = None
                self.table_nested = False
            if self.table_depth:
                self.table_nested = True
            self.table_depth += 1
        if self.table_depth != 1:
            return
        if tag in {'th', 'td'}:
            self.finish_cell()
            self.table_cell = (tag, [], table_cell_attributes(tag, attrs))
        elif tag == 'tr':
            self.finish_row()
        elif tag in {'br', 'p', 'div'} and self.table_cell:
            self.table_cell[1].append(' ')

    def finish_cell(self):
        if self.table_cell:
            tag, parts, attributes = self.table_cell
            value = ' '.join(''.join(parts).split())[:6000]
            self.table_row.append((tag, value, attributes))
            self.table_cell = None

    def finish_row(self):
        self.finish_cell()
        if self.table_row:
            self.table.append(self.table_row)
            self.table_row = []

    def finish_table(self):
        self.finish_row()
        values = [[text for _, text, _ in row] for row in self.table]
        body = table_body(values)
        has_attributes = any(attributes for row in self.table for _, _, attributes in row)
        has_header = bool(self.table) and all(tag == 'th' for tag, _, _ in self.table[0])
        mixed_headers = any(tag == 'th' for row in self.table[int(has_header):] for tag, _, _ in row)
        if not (self.table_nested or has_attributes or mixed_headers) and len(body) <= 12000 and table_rows(body):
            self.append_row('data_table' if has_header else 'data_table_plain', body)
            return
        if not self.table_nested and any(any(row) for row in values):
            markup = ['<table>']
            for row in self.table:
                cells = ''.join(f'<{tag}{attributes}>{escape(text)}</{tag}>' for tag, text, attributes in row)
                markup.append(f'<tr>{cells}</tr>')
            markup.append('</table>')
            fragment = '\n'.join(markup)
            if len(fragment) <= 12000:
                self.append_row('custom_html', fragment)
                return
        if self.table:
            self.omitted.add('tables')
        for row in values:
            text = ' · '.join(value for value in row if value)[:6000]
            if text:
                self.append_row('p', text)


    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        style = attrs.get('style') or ''
        if tag in {'script', 'form', 'button', 'iframe', 'video', 'audio', 'object', 'embed', 'canvas'}:
            self.omitted.add('interactive')
        if tag == 'style' or style or (tag == 'link' and 'stylesheet' in (attrs.get('rel') or '').lower().split()):
            self.omitted.add('styles')
        if tag == 'html' and not self.lang:
            self.lang = source_language(attrs.get('lang') or '') or source_language(attrs.get('xml:lang') or '')
        if tag == 'body' and (not self.hidden or self.hidden == ['head']):
            self.in_body = True
            self.hidden.clear()
            self.in_title = False
            self.apply_page_appearance(probe_key(self.getpos()), style)
        if tag == 'meta':
            name, content = (attrs.get('name') or '').lower(), attrs.get('content') or ''
            property_name = (attrs.get('property') or '').lower()
            if not self.meta_language and (attrs.get('http-equiv') or '').lower() == 'content-language':
                self.meta_language = source_language(content)
            if not self.locale and (property_name or name) == 'og:locale':
                self.locale = source_language(content)
            platform, _, field = (property_name or name).partition(':')
            limits = {'title': 240, 'description': 700, 'image': 2000,
                      'image:url': 2000, 'image:secure_url': 2000, 'image:alt': 240, 'card': 24}
            if platform in self.social and field in limits and content.strip():
                self.social[platform].setdefault(field, content.strip()[:limits[field]])
            if name in {'robots', 'googlebot', 'bingbot', 'yandex'} and detect_noindex(content):
                self.source_noindex = True
            if name == 'description' and not self.description:
                self.description = content.strip()[:700]
            elif name == 'theme-color' and HEX.fullmatch(content):
                self.accent = content
        if tag == 'link' and attrs.get('href') and not any(tag != 'head' for tag in self.hidden):
            relations = (attrs.get('rel') or '').lower().split()
            if 'canonical' in relations:
                self.omitted.add('canonical')
            if 'icon' in relations and len(self.icons) < 8:
                content_type = (attrs.get('type') or '').split(';', 1)[0].strip().lower()
                self.icons.append((attrs['href'][:2000], content_type))
        if tag == 'title' and not self.in_body and not self.title:
            self.in_title = True
        if tag in SKIP and (tag != 'head' or not self.in_body):
            self.hidden.append(tag)
        if not self.hidden:
            if tag == 'picture':
                self.picture = []
            elif tag == 'source' and self.picture is not None and len(self.picture) < 8:
                query, kind, srcset = (attrs.get(key) or '' for key in ('media', 'type', 'srcset'))
                srcset = srcset or attrs.get('data-srcset') or ''
                if len(query) <= 300 and srcset:
                    self.picture.append((query, kind.strip().lower(), srcset[:8000]))
            elif (tag == 'img' and len(self.images) < 8 and (self.picture or any(
                    attrs.get(key) for key in ('src', 'data-src', 'srcset', 'data-srcset')))):
                self.images.append((attrs, tuple(self.picture or ())))
        if not self.hidden and tag == 'nav':
            self.navigation_depth += 1
        if not self.hidden and tag == 'a' and len(self.links) < 40:
            self.link_href = (attrs.get('href') or '')[:2000]
            self.link_label = (attrs.get('aria-label') or '')[:180]
            action = action_link(attrs)
            if (not action and self.header_profile and not self.header_caption and not self.navigation_depth
                    and any(section.tag == 'header' for section in self.heading_containers)):
                self.header_link = brand_link(attrs)
                if self.header_link:
                    self.brand_profiles = self.profile_settings('', brand_style)
                    self.tagline_profiles = {}
                    self.tagline_start = self.tagline_end = None
            if action and self.computed and not self.navigation_depth:
                measured = {device: self.measured(device, '') for device in DEVICES}
                if any(values.get('--studio-action') == '1' and values.get('display') != 'none'
                       for values in map(declarations, measured.values())):
                    self.current_action = {device: hero_action(css) for device, css in measured.items()}
            self.link_kind = 'action' if action else 'navigation' if self.navigation_depth else 'reference'
            self.link_text = []
        if tag == 'small' and self.header_link and not self.hidden and self.tagline_start is None:
            self.tagline_start = len(self.link_text)
            self.tagline_profiles = self.profile_settings('', lambda css: brand_style(css, 'tagline'))
        if not self.hidden and (self.table_depth or tag == 'table' and not self.details_depth):
            self.start_table(tag, attrs)
            return
        if not self.hidden and tag == 'details':
            if not self.details_depth:
                self.finish()
                self.summary.clear()
                self.answer.clear()
            self.details_depth += 1
        if not self.hidden and self.details_depth:
            if self.details_depth == 1 and tag == 'summary':
                self.in_summary = True
            elif tag in {'p', 'br', 'li', 'div'}:
                self.answer.append(' ')
        if not self.hidden:
            if tag in LAYOUT_CONTAINERS and not self.details_depth:
                self.start_section(tag, style, attrs.get('id'))
            if tag == 'hr' and not self.details_depth:
                self.finish()
                self.append_row('hr', '')
            if tag in {'ol', 'ul'}:
                self.lists.append(tag)
            if tag in BLOCKS and not self.details_depth and not (self.navigation_depth and tag == 'li'):
                self.finish()
                self.current = self.lists[-1] if tag == 'li' and self.lists else tag
                if tag in HEADINGS or tag in {'p', 'figcaption'}:
                    self.current_id = attrs.get('id') or ''
                    box = self.heading_containers[-1].appearance if self.heading_containers else {}
                    text = self.profile_settings(style, lambda css: text_appearance(css, tag in HEADINGS))
                    if self.computed and tag == 'h1' and not self.lead_profiles:
                        for device in DEVICES:
                            measured = self.measured(device, '')
                            if measured:
                                css = declarations(measured)
                                self.preceding_content |= css.get('--studio-before') == '1'
                                values = panel_style(css)
                                if 'panel_edge' not in values:
                                    values.update(copy_layout(css))
                                pixels(values, css, 'min-height', 'min_height')
                                self.lead_profiles[device] = values
                    if self.computed and tag == 'p':
                        if not self.lead_profiles:
                            profiles = {device: self.measured(device, '') for device in DEVICES}
                            if any(declarations(css).get('--studio-overline') == '1' for css in profiles.values()):
                                self.overlines[len(self.rows)] = {device: overline_style(css) for device, css in profiles.items()}
                        elif self.intro is None and declarations(self.measured('desktop', '')).get('--studio-intro') == '1':
                            self.intro = len(self.rows)
                    self.current_appearance = (box, text)

    def start_section(self, tag, style, anchor):
        parent = self.heading_containers[-1] if self.heading_containers else None
        path = parent.path if parent else ()
        layout = {}
        if len(path) < MAX_CONTAINER_DEPTH and len(self.container_layouts) < 100:
            default_layout = container_appearance(style) if style else {}
            for device in DEVICES:
                measurement = self.measured(device, None)
                profile = default_layout.get(device) if measurement is None else container_appearance(measurement).get('desktop')
                if profile:
                    layout[device] = profile
        if tag not in HEADING_CONTAINERS and tag != 'div' and not self.computed:
            return
        if layout or path:
            self.finish()
        if layout:
            ident = uuid4().hex
            self.container_layouts[ident] = layout
            path += (ident,)
        appearance = self.profile_settings(style, lambda css: box_appearance(css) | text_appearance(css))
        if parent:
            appearance = nested_box(parent.appearance, appearance)
        if tag == 'header' and self.computed and not self.header_profile:
            self.header_profile = appearance
            for device in DEVICES:
                css = declarations(self.measured(device, ''))
                if css.get('--studio-hide-nav') == '1':
                    self.header_profile.setdefault(device, {})['auto_nav_hidden'] = True
        self.sections_seen += 1
        self.heading_containers.append(Section(tag, appearance, path, self.sections_seen, bool(layout)))
        if anchor:
            entry = (len(self.heading_containers), anchor)
            self.pending_container_ids.append(entry)
            self.pending_text_ids.append(entry)

    def handle_endtag(self, tag):
        if tag == 'title':
            self.in_title = False
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        if not self.hidden and tag == 'picture':
            self.picture = None
        if (not self.hidden and tag == 'small' and self.header_link and self.tagline_start is not None
                and self.tagline_end is None):
            self.tagline_end = len(self.link_text)
        if not self.hidden and tag == 'a':
            caption = ' '.join((''.join(self.link_text).strip() or self.link_label).split())[:180]
            if self.header_link and caption:
                # Only fold a trailing subtitle. Never reorder mixed text around an inline <small>.
                if self.tagline_end is not None and not ''.join(self.link_text[self.tagline_end:]).strip():
                    title = ' '.join(''.join(self.link_text[:self.tagline_start]).split())
                    subtitle = ' '.join(''.join(self.link_text[self.tagline_start:self.tagline_end]).split())
                    if 0 < len(title) <= 100 and 0 < len(subtitle) <= 160:
                        self.header_caption = title
                        self.header_tagline = subtitle
                        caption = f'{title} {subtitle}'[:180]
                if not self.header_caption and len(caption) <= 100:
                    self.header_caption = caption
            self.header_link = False
            if caption and self.link_href and len(self.links) < 40:
                if self.current_action is not None:
                    self.action_profiles[len(self.links)] = self.current_action
                self.links.append((caption, self.link_href, self.link_kind))
            elif self.link_kind == 'action':
                self.omitted.add('actions')
            self.current_action = None
            self.link_href = self.link_label = ''
            self.link_kind = 'reference'
            self.link_text = []
        if not self.hidden and tag == 'nav' and self.navigation_depth:
            self.navigation_depth -= 1
        if not self.hidden and self.table_depth:
            if self.table_depth == 1 and tag in {'th', 'td'}:
                self.finish_cell()
            elif self.table_depth == 1 and tag == 'tr':
                self.finish_row()
            if tag == 'table':
                self.table_depth -= 1
                if not self.table_depth:
                    self.finish_table()
            return
        if not self.hidden and self.details_depth:
            if tag == 'summary' and self.details_depth == 1:
                self.in_summary = False
            elif tag == 'details':
                self.details_depth -= 1
                if not self.details_depth:
                    label = ' '.join(''.join(self.summary).split()).replace('|', ' ')[:240]
                    answer = ' '.join(''.join(self.answer).split())[:5700]
                    if label and answer:
                        self.append_row('accordion', label + '|' + answer)
                    elif label or answer:
                        self.append_row('p', label or answer)
                    self.in_summary = False
        if self.current == tag or tag == 'li' and self.current in {'ol', 'ul'}:
            self.finish()
        if not self.hidden and not self.details_depth and tag in LAYOUT_CONTAINERS:
            for index in range(len(self.heading_containers) - 1, -1, -1):
                if self.heading_containers[index].tag == tag:
                    self.finish()
                    del self.heading_containers[index:]
                    for pending in (self.pending_container_ids, self.pending_text_ids):
                        while pending and pending[-1][0] > index:
                            pending.pop()
                    break
        if not self.hidden and self.lists and self.lists[-1] == tag:
            self.lists.pop()

    def handle_data(self, data):
        if self.in_title and len(self.title) < 240:
            self.title += data[:240]
        if (self.header_profile and not self.header_caption and not self.hidden and self.lasttag == 'header'
                and self.heading_containers and self.heading_containers[-1].tag == 'header'):
            caption = ' '.join(data.split())
            if 0 < len(caption) <= 100:
                self.header_caption = caption
        if not self.hidden:
            if self.table_depth:
                if self.table_depth == 1 and self.table_cell:
                    self.table_cell[1].append(data)
            elif self.details_depth:
                (self.summary if self.in_summary else self.answer).append(data)
            elif self.current and not (self.current == 'p' and self.link_href and self.link_kind == 'action'):
                self.content.append(data)
        if self.link_href and not self.hidden:
            self.link_text.append(data)

    def finish(self):
        value = re.sub(r'\s+', ' ', ''.join(self.content)).strip()
        if self.current and value:
            if self.current in HEADINGS:
                identifiers = [identifier for _, identifier in self.pending_container_ids]
                self.pending_container_ids.clear()
                self.pending_text_ids.clear()
                if self.current_id:
                    identifiers.append(self.current_id)
                if identifiers:
                    self.heading_ids[len(self.rows)] = identifiers
            elif self.current in {'p', 'figcaption'}:
                identifiers = [identifier for _, identifier in self.pending_text_ids]
                self.pending_text_ids.clear()
                if self.current_id:
                    identifiers.append(self.current_id)
                if identifiers:
                    self.text_ids[len(self.rows)] = identifiers
            if any(self.current_appearance):
                self.appearances[len(self.rows)] = self.current_appearance
            self.append_row(self.current, value[:6000])
        self.current = None
        self.current_id = ''
        self.current_appearance = ({}, {})
        self.content.clear()

def from_html(html, source, assets=None, include_gallery=False, report=None, *, source_robots='', header_language='',
              favicon_assets=None, computed=None, image_cache=None, freeze_images=False, component=False):
    doc = Document(computed)
    doc.feed(html)
    doc.close()
    if 'document-body' in doc.computed.get('desktop', {}):
        doc.apply_page_appearance('document-body', '')
    doc.finish()
    if doc.table_depth:
        doc.finish_table()
    if not any(value for _, value in doc.rows) and not (component and (doc.links or doc.images)):
        raise ValueError('В HTML не найден видимый текст для импорта.')
    first_h1 = None if component else next((i for i, row in enumerate(doc.rows) if row[0] == 'h1'), None)
    headline = (doc.rows[first_h1][1] if first_h1 is not None else doc.title.strip())[:240]
    headline = headline or urlsplit(source).hostname or 'Импорт'
    cards = [] if component else list(doc.social.values())
    social = {}
    for field in ('title', 'description'):
        value = next((card[field] for card in cards if field in card), '')
        if value:
            social['social_' + field] = value
    card = doc.social['twitter'].get('card', '').lower()
    if card in ('summary', 'summary_large_image'):
        social['twitter_card'] = card
    title = doc.title.strip()[:240] or social.get('social_title') or headline
    description = doc.description or social.get('social_description', '')
    hero = block('image' if component else 'hero', '' if component else headline, '' if component else description)
    blocks = [] if component else [block('header', headline), hero]
    heading, heading_ids, paragraphs, items = '', (), [], []
    section_appearance, heading_appearance, paragraph_appearance = {}, {}, {}
    placement = ((), None)
    anchors, fallback_anchors = {}, {}
    paragraph_ids = []
    for identifier in doc.heading_ids.get(first_h1, ()):
        anchors[identifier] = '#top'
    list_type = ''

    def apply_appearance(item, *profiles):
        for device in DEVICES:
            settings = {}
            for profile in profiles:
                settings.update(profile.get(device, {}))
            if len(profiles) == 3:
                split_typography(profiles[1].get(device, {}), profiles[2].get(device, {}), settings)
            if settings:
                apply_profile(item, device, settings)

    def apply_profile(item, device, settings):
        if item['kind'] == 'header':
            settings = {key: val for key, val in settings.items() if key in (
                'background_color', 'text_color', 'font', 'min_height', 'max_width', 'padding_inline', 'hidden',
                'auto_nav_hidden') or key.startswith(('brand_', 'tagline_'))}
        if item['kind'] == 'hero':
            settings.pop('border_width', None)
            settings.pop('border_color', None)
            if 'copy_width' in settings:
                settings.pop('padding_inline', None)
                settings.pop('max_width', None)
            elif settings.get('padding_inline') == 0:
                del settings['padding_inline']
        if item['kind'] == 'hero' or 'gradient_middle' in settings:
            layer = None
            if settings.get('gradient'):
                layer = dict(kind='gradient', color=settings['gradient_from'], end=settings['gradient_to'],
                             angle=settings['gradient_angle'])
                if 'gradient_middle' in settings:
                    layer.update(middle=settings['gradient_middle'], middle_position=settings['gradient_stop'])
            elif 'background_color' in settings:
                layer = dict(kind='solid', color=settings['background_color'])
            for key in list(settings):
                if key.startswith('gradient') or key == 'background_color':
                    del settings[key]
            if layer:
                settings['background'] = [layer]
        if settings:
            item.setdefault('layout', {})[device] = settings

    def same_visibility(left, right):
        return all(left.get(device, {}).get('hidden', False) == right.get(device, {}).get('hidden', False)
                   for device in DEVICES)

    box, typography = doc.appearances.get(first_h1, ({}, {}))
    measured_lead = first_h1 is not None and bool(doc.lead_profiles)
    intro = overline = None
    if measured_lead:
        header = blocks[0]
        if doc.header_profile:
            profile = doc.header_profile
            if doc.header_caption:
                header['title'] = doc.header_caption
                profile = nested_box(profile, doc.brand_profiles)
                if doc.header_tagline:
                    header['tagline'] = doc.header_tagline
                    profile = nested_box(profile, doc.tagline_profiles)
            apply_appearance(header, profile)
        else:
            # Keep the generated header editable but avoid adding a second title to the source.
            header['layout'] = {device: {'hidden': True} for device in DEVICES}
        box = nested_box(box, doc.lead_profiles)
        previous = first_h1 - 1
        if (previous >= 0 and previous in doc.overlines and doc.rows[previous][0] == 'p'
                and len(doc.rows[previous][1]) <= 160 and not doc.text_ids.get(previous)):
            overline = previous
            hero['overline'] = doc.rows[previous][1]
            box = nested_box(box, doc.overlines[previous])
        if (doc.intro == first_h1 + 1 and doc.intro < len(doc.rows)
                and doc.rows[doc.intro][0] == 'p' and not doc.text_ids.get(doc.intro)
                and same_visibility(typography, doc.appearances.get(doc.intro, ({}, {}))[1])):
            intro = doc.intro
            hero['body'] = doc.rows[intro][1]
        else:
            hero['body'] = ''
    _, intro_text = doc.appearances.get(intro, ({}, {}))
    apply_appearance(hero, box, typography, intro_text)

    def block_text(value):
        if len(value) > 12000:
            doc.omitted.add('limits')
        return value[:12000]

    def append(item):
        path, _ = placement
        if path:
            item['containers'] = list(path)
        blocks.append(item)

    def flush_text():
        nonlocal heading, heading_ids, section_appearance, heading_appearance, paragraph_appearance
        if heading or paragraphs:
            text = block('text', heading, block_text('\n\n'.join(paragraphs)))
            apply_appearance(text, section_appearance, heading_appearance, paragraph_appearance)
            append(text)
            for identifier in heading_ids:
                anchors.setdefault(identifier, '#block-' + text['id'])
            for identifier in paragraph_ids:
                fallback_anchors.setdefault(identifier, '#block-' + text['id'])
        heading, heading_ids = '', ()
        section_appearance, heading_appearance, paragraph_appearance = {}, {}, {}
        paragraphs.clear()
        paragraph_ids.clear()

    def flush_list():
        if items:
            kind = {'ol': 'steps', 'ul': 'checklist', 'accordion': 'accordion'}[list_type]
            append(block(kind, '', block_text('\n'.join(items))))
            items.clear()

    relocate = measured_lead and doc.preceding_content
    lead_position = None
    for index, (tag, value) in enumerate(doc.rows):
        if index == first_h1:
            if relocate:
                flush_list()
                flush_text()
                lead_position = len(blocks) - 1
            continue
        if index in (intro, overline):
            continue
        if len(blocks) >= 93:
            doc.omitted.add('limits')
            break
        location = doc.placements.get(index, ((), None))
        if location != placement:
            flush_list()
            flush_text()
            placement = location
        if tag in {'ol', 'ul', 'accordion'}:
            flush_text()
            if list_type != tag:
                flush_list()
                list_type = tag
            items.append(value)
            continue
        flush_list()
        box, typography = doc.appearances.get(index, ({}, {}))
        if tag in HEADINGS:
            flush_text()
            heading = value[:240]
            heading_ids = doc.heading_ids.get(index, ())
            section_appearance, heading_appearance = box, typography
        elif tag == 'hr':
            flush_text()
            append(block('divider'))
        elif tag in {'blockquote', 'data_table', 'data_table_plain', 'custom_html'}:
            flush_text()
            append(block('quote' if tag == 'blockquote' else tag, '', value))
        else:
            identifiers = doc.text_ids.get(index, ())
            if ((heading or paragraphs) and section_appearance != box
                    or heading and not same_visibility(heading_appearance, typography)
                    or paragraphs and (identifiers or paragraph_appearance != typography)):
                flush_text()
            section_appearance, paragraph_appearance = box, typography
            paragraphs.append(value)
            paragraph_ids.extend(identifiers)
    flush_list()
    flush_text()
    if relocate:
        # Keep the hero reserved even when the 93-block import limit cuts the preamble short.
        blocks.pop(1)
        if lead_position is None:
            lead_position = len(blocks)
        separate_containers(blocks, lead_position, doc.container_layouts)
        blocks.insert(lead_position, hero)
    anchors = {**fallback_anchors, **anchors}
    link_rows = {'navigation': [], 'action': [], 'reference': []}
    source_page = urldefrag(source).url
    destinations = set()
    attached_action = False
    for index, (caption, reference, kind) in sorted(enumerate(doc.links), key=lambda item: item[1][2] == 'reference'):
        reference = reference.strip()
        try:
            url = urljoin(source, reference)
            target, fragment = urldefrag(url)
        except ValueError:
            if kind == 'action':
                doc.omitted.add('actions')
            continue
        if fragment and (reference.startswith('#') or target == source_page):
            url = anchors.get(unquote(fragment), '')
            if not url:
                doc.omitted.add('anchors')
                continue
        elif not external(url):
            if kind == 'action':
                doc.omitted.add('actions')
            continue
        caption = caption.replace('|', ' ').strip()
        if not caption or len(url) > 1800 or '|' in url:
            if kind == 'action':
                doc.omitted.add('actions')
            continue
        destination = (kind == 'action', url)
        if destination in destinations:
            continue
        if (measured_lead and not attached_action and index in doc.action_profiles
                and kind == 'action' and len(caption) <= 100):
            hero.update(button=caption, url=url)
            for device, fields in doc.action_profiles[index].items():
                if fields:
                    hero.setdefault('layout', {}).setdefault(device, {}).update(fields)
            destinations.add(destination)
            attached_action = True
            continue
        line = caption + '|' + url
        rows = link_rows[kind]
        if sum(len(entry) + 1 for entry in rows) + len(line) > 12000:
            doc.omitted.add('limits')
            continue
        destinations.add(destination)
        rows.append(line)
    navigation, actions, references = (link_rows[kind] for kind in ('navigation', 'action', 'reference'))
    if navigation:
        # A single collected menu can also contain a long table of contents and footer links.
        position = 0 if component else blocks.index(hero) + 1 if measured_lead else 1
        blocks.insert(position, block('navigation', 'Навигация исходной страницы', '\n'.join(navigation)))
    if actions:
        if len(actions) == 1 and len(actions[0].partition('|')[0]) <= 100:
            caption, _, url = actions[0].partition('|')
            blocks.append(block('button', button=caption, url=url))
        else:
            blocks.append(block('button_group', 'Кнопки исходной страницы', '\n'.join(actions)))
    if references:
        blocks.append(block('links', 'Ссылки исходной страницы', '\n'.join(references)))
    if source and not component:
        blocks.append(block('links', 'Источник', button='Открыть исходную страницу', url=source))
    styled_blocks = sum(bool(item.get('layout')) for item in blocks)
    containers = {ident for item in blocks for ident in item.get('containers', ())}
    card_images = []
    has_images = bool(doc.images)
    for card in cards:
        secure = card.get('image:secure_url', '')
        image_references = [secure] if secure.startswith('https://') else []
        image_references.extend(card.get(key, '') for key in ('image', 'image:url'))
        has_images |= any(image_references)
        for reference in image_references:
            if url := image_url(source, reference):
                alt = ' '.join(card.get('image:alt', '').split())
                card_images.append(Image(url, alt, is_card=True))
    page_images = [image for attrs, picture in doc.images if (image := picture_image(source, attrs, picture))]
    images = []
    responsive_count = 0
    if assets is not None:
        images, responsive_count, failed = import_images(
            assets, page_images, card_images, include_gallery, hero, social, downloaded=image_cache, frozen=freeze_images)
        if failed or (has_images and not images):
            doc.omitted.add('images_failed')
        if component and images:
            blocks.insert(0, hero)
        if len(images) > 1:
            rows = [f'{name}|{alt}' for name, alt in images[1:]]
            blocks.append(block('gallery', 'Изображения исходной страницы', '\n'.join(rows)))
    elif has_images:
        doc.omitted.add('images_skipped')
    if not blocks:
        raise ValueError('В выбранном блоке нет элементов для переноса. Проверьте настройки импорта изображений.')
    favicon = ''
    if favicon_assets is not None and doc.icons:
        favicon = collect_favicon(doc.icons, source, favicon_assets)
        if not favicon:
            doc.omitted.add('favicon_failed')
    elif doc.icons:
        doc.omitted.add('favicon_skipped')
    language = doc.lang or doc.meta_language or source_language(header_language) or doc.locale
    if report is not None:
        if not language and not component:
            doc.omitted.add('language')
        if doc.source_noindex or detect_noindex(source_robots):
            doc.omitted.add('noindex')
        messages = {
            'styles': 'Поддерживаемые встроенные CSS-свойства преобразованы в настройки редактора. Таблицы стилей и остальные свойства требуют ручной настройки.',
            'interactive': 'Скрипты, формы и интерактивные вставки требуют ручной настройки.',
            'tables': 'Вложенные или слишком большие таблицы упрощены до текста.',
            'limits': 'Часть контента пропущена из-за ограничения размера или числа блоков.',
            'actions': 'Некоторые кнопки пропущены: для переноса нужны подпись и поддерживаемая ссылка.',
            'anchors': 'Некоторые ссылки на разделы пропущены: их цели отсутствуют среди импортированных блоков.',
            'canonical': 'Исходный canonical пропущен. Укажите публичный адрес нового проекта в SEO-настройках.',
            'language': 'Язык источника не определён. В SEO-настройках пока установлен русский.',
            'noindex': 'Источник содержит запрет индексации. Проверьте политику индексации перед публикацией нового проекта.',
            'favicon_failed': 'Значок сайта не удалось перенести. Импорт поддерживает PNG до 256 КиБ и 512 × 512 px.',
            'favicon_skipped': 'Значок сайта пропущен. Его можно добавить в SEO-настройках.',
            'images_skipped': 'Изображения пропущены. Их можно добавить в редакторе.',
            'images_failed': 'Некоторые изображения не удалось загрузить в поддерживаемом формате.',
        }
        report.update(blocks=len(blocks), images=len(images), responsive_images=responsive_count,
                      styled_blocks=styled_blocks, containers=len(containers), favicon=bool(favicon),
                      links=len(navigation) + len(actions) + len(references) + int(attached_action),
                      warnings=[message for key, message in messages.items() if key in doc.omitted])
    data = project(headline[:140], description, doc.background, doc.accent, blocks)
    if favicon:
        data['favicon'] = favicon
    if doc.theme:
        data['theme_style'] = doc.theme
    if containers:
        data['container_layout'] = {ident: layout for ident, layout in doc.container_layouts.items() if ident in containers}
    return dict(data, title=title, lang=language or 'ru', motion=False, **social)

def import_images(assets, page_images, card_images, include_gallery, hero, social, *, downloaded=None, frozen=False):
    adaptive = bool(page_images and page_images[0].variants)
    attempts = (6 if include_gallery else 2) + (3 if adaptive else 0)
    per_request = 4 if include_gallery or adaptive else 7
    deadline = monotonic() + (16 if include_gallery or adaptive else 14)
    downloaded = {} if downloaded is None else downloaded
    failed = any(not filename for filename in downloaded.values())

    def fetch(url):
        nonlocal failed
        if url in downloaded:
            return downloaded[url]
        remaining = deadline - monotonic()
        if frozen or len(downloaded) >= attempts or remaining <= 0:
            failed = True
            return ''
        downloaded[url] = ''
        try:
            payload, _, _ = fetch_resource(url, IMAGE_TYPES, MAX_BYTES, time_limit=min(per_request, remaining))
            extension = media_type(payload)
            if extension not in {'webp', 'png', 'jpg', 'avif'}:
                raise ValueError('Unsupported image.')
        except ValueError:
            failed = True
            return ''
        name = f'{sha256(payload).hexdigest()}.{extension}'
        write_asset(assets, name, payload)
        downloaded[url] = name
        return name

    lead = page_images[0] if adaptive else None
    name = fetch(lead.url) if lead else ''
    if not name and lead:
        # Keep a visible image even when the desktop candidate is unavailable.
        name = next((filename for url in lead.variants.values() if (filename := fetch(url))), '')
    variants = 0
    if name:
        hero.update(image=name, alt=lead.alt)
        for device, url in lead.variants.items():
            alternate = fetch(url)
            if alternate and alternate != name:
                hero.setdefault('layout', {}).setdefault(device, {})['image'] = alternate
                variants += 1
        for image in card_images:
            if card_name := fetch(image.url):
                social.update(social_image=card_name, social_alt=image.alt)
                break
        images = [(name, lead.alt)]
        candidates = page_images[1:]
    else:
        images = []
        candidates = card_images + page_images

    limit = 4 if include_gallery else 1
    seen_names = {filename for filename, _ in images}
    for image in candidates:
        if len(images) >= limit:
            break
        filename = fetch(image.url)
        if not filename or filename in seen_names:
            continue
        if not images:
            hero.update(image=filename, alt=image.alt)
            if image.is_card:
                social.update(social_image=filename, social_alt=image.alt)
        seen_names.add(filename)
        images.append((filename, image.alt))
    return images, variants, failed


def collect_favicon(icons, source, assets):
    seen = set()
    deadline = monotonic() + 7
    for reference, content_type in icons:
        if content_type not in ('', 'image/png'):
            continue
        try:
            url = urljoin(source, reference.strip())
        except ValueError:
            continue
        if not external(url) or url in seen:
            continue
        remaining = deadline - monotonic()
        if len(seen) >= 3 or remaining <= 0:
            break
        seen.add(url)
        try:
            payload, _, _ = fetch_resource(url, {'image/png'}, ICON_LIMIT, time_limit=min(remaining, 4))
            if (media_type(payload) != 'png' or len(payload) < 45 or
                    payload[8:16] != b'\x00\x00\x00\rIHDR'):
                continue
        except ValueError:
            continue
        width = int.from_bytes(payload[16:20], 'big')
        height = int.from_bytes(payload[20:24], 'big')
        if not (1 <= width <= 512 and 1 <= height <= 512):
            continue
        name = f'{sha256(payload).hexdigest()}.png'
        write_asset(assets, name, payload)
        return name
    return ''


def decode_html_file(raw):
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise ValueError('Сохраните HTML-файл в кодировке UTF-8.') from exc


def import_file(raw, report=None):
    return from_html(decode_html_file(raw), '', report=report)


def load_page(url):
    if not isinstance(url, str) or len(url) > 2000:
        raise ValueError('Введите корректный адрес страницы.')
    observation = {}
    html, source = fetch_html(url.strip(), observation=observation)
    return html, source, observation


def import_page(html, source, observation, assets=None, include_gallery=False, report=None, *, favicon_assets=None,
                computed=None, image_cache=None, freeze_images=False):
    return from_html(html, source, assets, include_gallery, report,
                     source_robots=observation.get('robots', ''), header_language=observation.get('language', ''),
                     favicon_assets=favicon_assets, computed=computed, image_cache=image_cache, freeze_images=freeze_images)


def import_url(url, assets=None, include_gallery=False, report=None, *, favicon_assets=None):
    return import_page(*load_page(url), assets, include_gallery, report, favicon_assets=favicon_assets)
