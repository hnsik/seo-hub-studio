"""Import a public HTML document as editable blocks."""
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

from backup import media_type, write_asset
from block_markup import table_body, table_cell_attributes, table_rows
from presets import block, project
from render import HEX, LANG, external

MAX_BYTES = 1_500_000
HTML_TYPES = {'text/html', 'application/xhtml+xml'}
IMAGE_TYPES = {'image/webp', 'image/png', 'image/jpeg'}
ICON_LIMIT = 256 * 1024
SKIP = {'script', 'style', 'template', 'noscript', 'svg', 'iframe', 'head'}
HEADING_CONTAINERS = {'section', 'article'}
HEADINGS = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
BLOCKS = {*HEADINGS, 'p', 'li', 'blockquote', 'summary', 'figcaption'}


class RedirectOutsideOrigin(ValueError):
    pass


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
                path = quote(parts.path or '/', safe="/:@%+;,=-._~!()*'")
                if parts.query:
                    path += '?' + quote(parts.query, safe="/?:@%+;,=&-._~!()*'")
                connection.request('GET', path, headers={'Accept': accept,
                                                         'User-Agent': 'SEOHubStudio/1'})
                certificate = (connection.sock.getpeercert()
                               if observation is not None and isinstance(connection.sock, ssl.SSLSocket) else {})
                response = connection.getresponse()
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


class Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lang = ''
        self.meta_language = ''
        self.locale = ''
        self.title = ''
        self.description = ''
        self.accent = '#8b5cf6'
        self.background = '#101827'
        self.in_title = False
        self.in_body = False
        self.hidden = []
        self.current = None
        self.current_id = ''
        self.heading_ids = {}
        self.heading_containers = []
        self.pending_container_ids = []
        self.pending_text_ids = []
        self.text_ids = {}
        self.navigation_depth = 0
        self.content = []
        self.rows = []
        self.social = {'og': {}, 'twitter': {}}
        self.source_noindex = False
        self.images = []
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
            self.rows.append(('data_table' if has_header else 'data_table_plain', body))
            return
        if not self.table_nested and any(any(row) for row in values):
            markup = ['<table>']
            for row in self.table:
                cells = ''.join(f'<{tag}{attributes}>{escape(text)}</{tag}>' for tag, text, attributes in row)
                markup.append(f'<tr>{cells}</tr>')
            markup.append('</table>')
            fragment = '\n'.join(markup)
            if len(fragment) <= 12000:
                self.rows.append(('custom_html', fragment))
                return
        if self.table:
            self.omitted.add('tables')
        for row in values:
            text = ' · '.join(value for value in row if value)[:6000]
            if text:
                self.rows.append(('p', text))


    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in {'script', 'form', 'button', 'iframe', 'video', 'audio', 'object', 'embed', 'canvas'}:
            self.omitted.add('interactive')
        if tag == 'style' or attrs.get('style') or (tag == 'link' and 'stylesheet' in (attrs.get('rel') or '').lower().split()):
            self.omitted.add('styles')
        if tag == 'html' and not self.lang:
            self.lang = source_language(attrs.get('lang') or '') or source_language(attrs.get('xml:lang') or '')
        if tag == 'body' and (not self.hidden or self.hidden == ['head']):
            self.in_body = True
            self.hidden.clear()
            self.in_title = False
            # Extract a single literal color without importing or evaluating CSS.
            declarations = (attrs.get('style') or '').split(';')
            for declaration in declarations:
                key, separator, value = declaration.partition(':')
                color = value.strip()
                if separator and key.strip().lower() in {'background', 'background-color'} and HEX.fullmatch(color):
                    channels = [int(color[index:index + 2], 16) for index in (1, 3, 5)]
                    # Keep the imported background compatible with the fixed light text theme.
                    if sum(channel * weight for channel, weight in zip(channels, (0.213, 0.715, 0.072))) <= 75:
                        self.background = color.lower()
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
        if not self.hidden and tag == 'img' and len(self.images) < 8:
            address = attrs.get('src') or attrs.get('data-src') or ''
            if address:
                self.images.append((address[:2000], (attrs.get('alt') or '')[:240]))
        if not self.hidden and tag == 'nav':
            self.navigation_depth += 1
        if not self.hidden and tag == 'a' and len(self.links) < 40:
            self.link_href = (attrs.get('href') or '')[:2000]
            self.link_label = (attrs.get('aria-label') or '')[:180]
            classes = (attrs.get('class') or '').lower().split()
            action = (attrs.get('role') or '').lower() == 'button' or any(
                name in {'btn', 'button', 'cta', 'wp-block-button__link', 'elementor-button'} for name in classes)
            self.link_kind = 'action' if action else 'navigation' if self.navigation_depth else 'reference'
            self.link_text = []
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
            if tag in HEADING_CONTAINERS and not self.details_depth:
                self.heading_containers.append(tag)
                if attrs.get('id'):
                    entry = (len(self.heading_containers), attrs['id'])
                    self.pending_container_ids.append(entry)
                    self.pending_text_ids.append(entry)
            if tag == 'hr' and not self.details_depth:
                self.finish()
                self.rows.append(('hr', ''))
            if tag in {'ol', 'ul'}:
                self.lists.append(tag)
            if tag in BLOCKS and not self.details_depth and not (self.navigation_depth and tag == 'li'):
                self.finish()
                self.current = self.lists[-1] if tag == 'li' and self.lists else tag
                if tag in HEADINGS or tag in {'p', 'figcaption'}:
                    self.current_id = attrs.get('id') or ''

    def handle_endtag(self, tag):
        if tag == 'title':
            self.in_title = False
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        if not self.hidden and tag == 'a':
            caption = ' '.join((''.join(self.link_text).strip() or self.link_label).split())[:180]
            if caption and self.link_href and len(self.links) < 40:
                self.links.append((caption, self.link_href, self.link_kind))
            elif self.link_kind == 'action':
                self.omitted.add('actions')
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
                        self.rows.append(('accordion', label + '|' + answer))
                    elif label or answer:
                        self.rows.append(('p', label or answer))
                    self.in_summary = False
        if self.current == tag or tag == 'li' and self.current in {'ol', 'ul'}:
            self.finish()
        if not self.hidden and not self.details_depth and tag in HEADING_CONTAINERS:
            for index in range(len(self.heading_containers) - 1, -1, -1):
                if self.heading_containers[index] == tag:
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
            self.rows.append((self.current, value[:6000]))
        self.current = None
        self.current_id = ''
        self.content.clear()

def from_html(html, source, assets=None, include_gallery=False, report=None, *, source_robots='', header_language='', favicon_assets=None):
    doc = Document()
    doc.feed(html)
    doc.close()
    doc.finish()
    if doc.table_depth:
        doc.finish_table()
    if not any(value for _, value in doc.rows):
        raise ValueError('В HTML не найден видимый текст для импорта.')
    first_h1 = next((i for i, row in enumerate(doc.rows) if row[0] == 'h1'), None)
    headline = (doc.rows[first_h1][1] if first_h1 is not None else doc.title.strip())[:240]
    headline = headline or urlsplit(source).hostname or 'Импорт'
    cards = list(doc.social.values())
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
    hero = block('hero', headline, description)
    blocks = [block('header', headline), hero]
    heading, heading_ids, paragraphs, items = '', (), [], []
    anchors, fallback_anchors = {}, {}
    paragraph_ids = []
    for identifier in doc.heading_ids.get(first_h1, ()):
        anchors[identifier] = '#top'
    list_type = ''

    def block_text(value):
        if len(value) > 12000:
            doc.omitted.add('limits')
        return value[:12000]

    def flush_text():
        nonlocal heading, heading_ids
        if heading or paragraphs:
            text = block('text', heading, block_text('\n\n'.join(paragraphs)))
            blocks.append(text)
            for identifier in heading_ids:
                anchors.setdefault(identifier, '#block-' + text['id'])
            for identifier in paragraph_ids:
                fallback_anchors.setdefault(identifier, '#block-' + text['id'])
        heading, heading_ids = '', ()
        paragraphs.clear()
        paragraph_ids.clear()

    def flush_list():
        if items:
            kind = {'ol': 'steps', 'ul': 'checklist', 'accordion': 'accordion'}[list_type]
            blocks.append(block(kind, '', block_text('\n'.join(items))))
            items.clear()

    for index, (tag, value) in enumerate(doc.rows):
        if index == first_h1:
            continue
        if len(blocks) >= 93:
            doc.omitted.add('limits')
            break
        if tag in {'ol', 'ul', 'accordion'}:
            flush_text()
            if list_type != tag:
                flush_list()
                list_type = tag
            items.append(value)
            continue
        flush_list()
        if tag in HEADINGS:
            flush_text()
            heading = value[:240]
            heading_ids = doc.heading_ids.get(index, ())
        elif tag == 'hr':
            flush_text()
            blocks.append(block('divider'))
        elif tag in {'blockquote', 'data_table', 'data_table_plain', 'custom_html'}:
            flush_text()
            blocks.append(block('quote' if tag == 'blockquote' else tag, '', value))
        else:
            identifiers = doc.text_ids.get(index, ())
            if identifiers and paragraphs:
                flush_text()
            paragraphs.append(value)
            paragraph_ids.extend(identifiers)
    flush_list()
    flush_text()
    anchors = {**fallback_anchors, **anchors}
    link_rows = {'navigation': [], 'action': [], 'reference': []}
    source_page = urldefrag(source).url
    destinations = set()
    for caption, reference, kind in sorted(doc.links, key=lambda item: item[2] == 'reference'):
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
        line = caption + '|' + url
        rows = link_rows[kind]
        if sum(len(entry) + 1 for entry in rows) + len(line) > 12000:
            doc.omitted.add('limits')
            continue
        destinations.add(destination)
        rows.append(line)
    navigation, actions, references = (link_rows[kind] for kind in ('navigation', 'action', 'reference'))
    if navigation:
        blocks.insert(1, block('navigation', 'Навигация исходной страницы', '\n'.join(navigation)))
    if actions:
        if len(actions) == 1 and len(actions[0].partition('|')[0]) <= 100:
            caption, _, url = actions[0].partition('|')
            blocks.append(block('button', button=caption, url=url))
        else:
            blocks.append(block('button_group', 'Кнопки исходной страницы', '\n'.join(actions)))
    if references:
        blocks.append(block('links', 'Ссылки исходной страницы', '\n'.join(references)))
    if source:
        blocks.append(block('links', 'Источник', button='Открыть исходную страницу', url=source))
    candidates = []
    for card in cards:
        secure = card.get('image:secure_url', '')
        image_references = [secure] if secure.startswith('https://') else []
        image_references.extend(card.get(key, '') for key in ('image', 'image:url'))
        candidates.extend((reference, card.get('image:alt', ''), True)
                          for reference in image_references if reference)
    candidates.extend((reference, alt, False) for reference, alt in doc.images)
    images = []
    if assets is not None:
        images, failed = collect_images(candidates, source, assets, include_gallery)
        if failed or (candidates and not images):
            doc.omitted.add('images_failed')
        if images:
            name, alt, is_card = images[0]
            hero.update(image=name, alt=alt)
            if is_card:
                social.update(social_image=name, social_alt=alt)
        if len(images) > 1:
            rows = [f'{name}|{alt}' for name, alt, _ in images[1:]]
            blocks.append(block('gallery', 'Изображения исходной страницы', '\n'.join(rows)))
    elif candidates:
        doc.omitted.add('images_skipped')
    favicon = ''
    if favicon_assets is not None and doc.icons:
        favicon = collect_favicon(doc.icons, source, favicon_assets)
        if not favicon:
            doc.omitted.add('favicon_failed')
    elif doc.icons:
        doc.omitted.add('favicon_skipped')
    language = doc.lang or doc.meta_language or source_language(header_language) or doc.locale
    if report is not None:
        if not language:
            doc.omitted.add('language')
        if doc.source_noindex or detect_noindex(source_robots):
            doc.omitted.add('noindex')
        messages = {
            'styles': 'Использованы стили редактора. Исходные CSS-стили перенесены только как поддерживаемые цвета.',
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
        report.update(blocks=len(blocks), images=len(images), favicon=bool(favicon),
                      links=len(navigation) + len(actions) + len(references),
                      warnings=[message for key, message in messages.items() if key in doc.omitted])
    data = project(headline[:140], description, doc.background, doc.accent, blocks)
    if favicon:
        data['favicon'] = favicon
    return dict(data, title=title, lang=language or 'ru', motion=False, **social)

def collect_images(candidates, source, assets, include_gallery):
    limit = 4 if include_gallery else 1
    attempts = 6 if include_gallery else 2
    per_request = 4 if include_gallery else 7
    deadline = monotonic() + (16 if include_gallery else 14)
    seen_urls, seen_files, result = set(), set(), []
    failed = False
    for reference, alt, is_card in candidates:
        try:
            url = urljoin(source, reference)
        except ValueError:
            continue
        if url in seen_urls or not external(url):
            continue
        remaining = deadline - monotonic()
        if len(seen_urls) >= attempts or remaining <= 0:
            break
        seen_urls.add(url)
        try:
            payload, _, _ = fetch_resource(url, IMAGE_TYPES, MAX_BYTES, time_limit=min(per_request, remaining))
            ext = media_type(payload)
        except ValueError:
            failed = True
            continue
        if ext not in {'webp', 'png', 'jpg'}:
            failed = True
            continue
        name = f'{sha256(payload).hexdigest()}.{ext}'
        if name in seen_files:
            continue
        write_asset(assets, name, payload)
        seen_files.add(name)
        result.append((name, ' '.join(alt.split()), is_card))
        if len(result) == limit:
            break
    return result, failed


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


def import_file(raw, report=None):
    try:
        html = raw.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise ValueError('Сохраните HTML-файл в кодировке UTF-8.') from exc
    return from_html(html, '', report=report)


def import_url(url, assets=None, include_gallery=False, report=None, *, favicon_assets=None):
    if not isinstance(url, str) or len(url) > 2000:
        raise ValueError('Введите корректный адрес страницы.')
    observation = {}
    html, source = fetch_html(url.strip(), observation=observation)
    return from_html(html, source, assets, include_gallery, report,
                     source_robots=observation.get('robots', ''), header_language=observation.get('language', ''),
                     favicon_assets=favicon_assets)
