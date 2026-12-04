"""Resolve an offline graph of same-origin JavaScript modules."""
from dataclasses import dataclass
from json import dumps, loads
from urllib.parse import urldefrag, urljoin

MAX_MODULES = 24
MAX_REFERENCES = 96
MAX_IMPORT_MAP = 64 * 1024


@dataclass
class Module:
    filename: str
    body: bytes
    source: str
    meta_url: str


def javascript_parser():
    try:
        from tree_sitter import Language, Parser
        from tree_sitter_javascript import language
    except ImportError as exc:
        raise ValueError('Для импорта зависимостей установите requirements-code.txt.') from exc
    return Parser(Language(language()))


def module_references(parser, body):
    pending = [parser.parse(body).root_node]
    while pending:
        node = pending.pop()
        if node.type in ('import_statement', 'export_statement'):
            specifier = node.child_by_field_name('source')
            if specifier is not None:
                yield specifier
        elif node.type == 'call_expression':
            target = node.child_by_field_name('function')
            if target is not None and target.type == 'import':
                arguments = node.child_by_field_name('arguments')
                if arguments is not None:
                    yield next((part for part in arguments.named_children if not part.is_extra), None)
        pending.extend(reversed(node.named_children))


def literal(body, node):
    if node is None or node.type != 'string':
        return ''
    raw = body[node.start_byte:node.end_byte]
    if not 3 <= len(raw) <= 2002 or raw[0] not in (34, 39) or raw[-1] != raw[0] or b'\\' in raw:
        return ''
    return raw[1:-1].decode('utf-8')


def resolve(specifier, source):
    if not source or not specifier.startswith(('./', '../', '/', 'https://', 'http://')):
        return ''
    return urldefrag(urljoin(source, specifier))[0]


def import_map(raw, base):
    if not base or not raw or len(raw.encode('utf-8')) > MAX_IMPORT_MAP:
        return {}
    try:
        document = loads(raw)
    except (ValueError, RecursionError):
        return {}
    entries = document.get('imports') if isinstance(document, dict) else None
    if not isinstance(entries, dict) or len(entries) > MAX_REFERENCES:
        return {}
    result = {}
    for key, target in entries.items():
        if not 1 <= len(key) <= 2000:
            continue
        try:
            alias = resolve(key, base) or key
            url = resolve(target, base) if isinstance(target, str) and len(target) <= 2000 else ''
        except ValueError:
            continue
        result[alias] = url if not alias.endswith('/') or url.endswith('/') else ''
    return result


def resolve_module(specifier, source, mapped, prefixes):
    absolute = resolve(specifier, source)
    key = absolute or specifier
    if key in mapped:
        return mapped[key]
    for prefix in prefixes:
        if key.startswith(prefix):
            base = mapped[prefix]
            suffix = key[len(prefix):]
            url = urljoin(base, suffix) if base else ''
            return url if url.startswith(base) else ''
    return absolute


def set_module_url(module, body):
    if not module.meta_url:
        return body
    bom = b'\xef\xbb\xbf'
    start = len(bom) if body.startswith(bom) else 0
    if body[start:].startswith(b'#!'):
        _, _, following = body[start:].partition(b'\n')
        start = len(body) - len(following)
    return body[:start] + b'\nimport.meta.url = ' + dumps(module.meta_url).encode() + b';\n' + body[start:]


class Modules:
    def __init__(self):
        self.entries = []
        self.urls = {}
        self.unavailable = 0

    def add(self, code, source, requested='', *, meta_url=None):
        if len(self.entries) >= MAX_MODULES:
            raise ValueError('Превышено число модулей импорта.')
        module = Module(f'/modules/{len(self.entries)}.js', code.encode('utf-8'), source,
                        source if meta_url is None else meta_url)
        self.entries.append(module)
        if requested:
            self.urls[requested] = module
            self.urls.setdefault(source, module)
        return module

    def preload(self, download, mapped):
        if not self.entries:
            return {}
        parser = javascript_parser()
        prefixes = sorted((key for key in mapped if key.endswith('/')), key=len, reverse=True)
        attempted = set()
        remaining = MAX_REFERENCES
        # Appending dependencies while walking the entries lets circular imports reuse a module's URL.
        for module in self.entries:
            body, replacements = module.body, []
            for site in module_references(parser, body):
                if not remaining:
                    self.unavailable += 1
                    break
                remaining -= 1
                try:
                    url = resolve_module(literal(body, site), module.source, mapped, prefixes)
                    target = self.urls.get(url)
                    if not target:
                        if not url or url in attempted or len(self.entries) >= MAX_MODULES:
                            raise ValueError('Модуль недоступен для импорта.')
                        attempted.add(url)
                        code, final = download(url)
                        target = self.urls.get(final)
                        if target is None:
                            target = self.add(code, final, url)
                        else:
                            self.urls[url] = target
                    replacement = target.filename
                except ValueError:
                    self.unavailable += 1
                    replacement = '/unavailable.js'
                if site is not None and site.type == 'string':
                    replacements.append((site.start_byte, site.end_byte, dumps(replacement).encode()))
            for start, end, value in sorted(replacements, reverse=True):
                body = body[:start] + value + body[end:]
            module.body = set_module_url(module, body)
        return {entry.filename: entry.body for entry in self.entries}
