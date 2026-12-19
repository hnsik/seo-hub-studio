"""Accept the static drawing subset of SVG used by local media assets."""
import re
from xml.etree import ElementTree as XML

LIMIT = 512 * 1024
NAMESPACE = 'http://www.w3.org/2000/svg'
PREFIX = '{' + NAMESPACE + '}'
ELEMENTS = {
    'svg': {'viewBox', 'width', 'height', 'preserveAspectRatio'},
    'g': set(), 'defs': set(), 'title': set(), 'desc': set(),
    'path': {'d', 'pathLength'}, 'rect': {'x', 'y', 'width', 'height', 'rx', 'ry'},
    'circle': {'cx', 'cy', 'r'}, 'ellipse': {'cx', 'cy', 'rx', 'ry'},
    'line': {'x1', 'y1', 'x2', 'y2'}, 'polyline': {'points'}, 'polygon': {'points'},
    'linearGradient': {'x1', 'y1', 'x2', 'y2', 'gradientUnits', 'gradientTransform', 'spreadMethod'},
    'radialGradient': {'cx', 'cy', 'r', 'fx', 'fy', 'fr', 'gradientUnits', 'gradientTransform', 'spreadMethod'},
    'stop': {'offset', 'stop-color', 'stop-opacity'},
}
COMMON = {'id', 'transform', 'fill', 'fill-rule', 'fill-opacity', 'opacity', 'stroke', 'stroke-width',
          'stroke-linecap', 'stroke-linejoin', 'stroke-miterlimit', 'stroke-dasharray', 'stroke-dashoffset',
          'stroke-opacity', 'vector-effect', 'color', 'role', 'aria-label', 'aria-hidden', 'aria-labelledby'}
PAINT = {'fill', 'stroke', 'stop-color', 'color'}
GRADIENTS = {'linearGradient', 'radialGradient'}
IDENTIFIER = r'[A-Za-z_][A-Za-z0-9_.-]{0,63}'
COLOR = re.compile(r'(?:[a-zA-Z]+|\#[0-9a-fA-F]{3,8}|(?:rgb|rgba|hsl|hsla)\([+\-.0-9%, /]+\))\Z')
REFERENCE = re.compile(r'url\(#(' + IDENTIFIER + r')\)\Z')
ERROR = 'SVG должен содержать только статические фигуры и локальные градиенты.'


def canonical_svg(raw):
    if len(raw) > LIMIT:
        raise ValueError('Размер SVG превышает 512 КБ.')
    try:
        text = raw.decode('utf-8-sig')
        if re.search(r'<!\s*(?:DOCTYPE|ENTITY)', text, re.IGNORECASE):
            raise ValueError(ERROR)
        root = XML.fromstring(text)
    except (UnicodeError, XML.ParseError) as exc:
        raise ValueError('Выберите корректный SVG в UTF-8.') from exc
    if root.tag not in ('svg', PREFIX + 'svg'):
        raise ValueError(ERROR)
    prefix = PREFIX if root.tag == PREFIX + 'svg' else ''
    stack = [(root, 0)]
    ids = {}
    references = set()
    processed = 0
    while stack:
        node, depth = stack.pop()
        tag = node.tag.removeprefix(prefix)
        processed += 1
        if (tag not in ELEMENTS or node.tag != prefix + tag or (depth and tag == 'svg') or
                depth > 24 or processed > 2048 or (node.tail or '').strip()):
            raise ValueError(ERROR)
        if tag in ('title', 'desc'):
            if len(node) or len(node.text or '') > 1024:
                raise ValueError(ERROR)
        elif (node.text or '').strip():
            raise ValueError(ERROR)
        else:
            node.text = None
        node.tail = None
        attrs = {}
        for key, value in sorted(node.attrib.items()):
            value = value.strip()
            if key not in ELEMENTS[tag] | COMMON or len(value) > (128 * 1024 if key in ('d', 'points') else 1024):
                raise ValueError(ERROR)
            if key == 'id':
                if not re.fullmatch(IDENTIFIER, value) or value in ids:
                    raise ValueError(ERROR)
                ids[value] = tag
            if key in PAINT and not COLOR.fullmatch(value):
                match = REFERENCE.fullmatch(value) if key in ('fill', 'stroke') else None
                if not match:
                    raise ValueError(ERROR)
                references.add(match[1])
            attrs[key] = value
        node.tag = tag
        node.attrib = attrs
        stack.extend((child, depth + 1) for child in node)
    if any(ids.get(ident) not in GRADIENTS for ident in references):
        raise ValueError(ERROR)
    root.set('xmlns', NAMESPACE)
    result = XML.tostring(root, encoding='utf-8')
    if len(result) > LIMIT:
        raise ValueError('Размер SVG превышает 512 КБ.')
    return result
