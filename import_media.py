"""Select local editor variants from the source page's responsive image markup."""
from dataclasses import dataclass, field
import re
from urllib.parse import urldefrag, urljoin

from render import external

IMAGE_TYPES = {'image/webp', 'image/png', 'image/jpeg', 'image/avif'}
WIDTHS = {'mobile': 390, 'tablet': 768, 'desktop': 1366}
MEDIA_WIDTH = re.compile(r'\(\s*(min|max)-width\s*:\s*(\d{1,5})px\s*\)')
ASCII_SPACE = ' \t\r\n\f'


@dataclass(frozen=True)
class Image:
    url: str
    alt: str
    is_card: bool = False
    variants: dict = field(default_factory=dict)


def image_url(source, reference):
    if not reference or len(reference) > 2000:
        return ''
    try:
        url = urldefrag(urljoin(source, reference.strip())).url
    except ValueError:
        return ''
    return url if external(url) else ''


def media_matches(query, width):
    if not query.strip():
        return True
    for alternative in query.lower().split(','):
        terms = re.split(r'\s+and\s+', alternative.strip())
        if terms[0] in {'all', 'screen'}:
            terms.pop(0)
        for term in terms:
            limits = MEDIA_WIDTH.fullmatch(term.strip())
            if not limits:
                break
            operator, edge = limits.groups()
            if (operator == 'max' and width > int(edge)) or (operator == 'min' and width < int(edge)):
                break
        else:
            return True
    return False


def srcset_candidates(source, value):
    rest = value[:8000]
    descriptors = []
    for _ in range(16):
        rest = rest.lstrip(ASCII_SPACE + ',')
        if not rest:
            break
        token = re.match(r'[^ \t\r\n\f]+', rest)[0]
        rest = rest[len(token):]
        attrs = ''
        if not token.endswith(','):
            attrs, _, rest = rest.partition(',')
        url = image_url(source, token.rstrip(','))
        attrs = attrs.strip()
        if not url:
            continue
        if not attrs:
            descriptors.append(('x', 1, url))
        elif re.fullmatch(r'[1-9]\d{0,4}w', attrs):
            descriptors.append(('w', int(attrs[:-1]), url))
        elif re.fullmatch(r'(?:\d{1,2}(?:\.\d{1,3})?|\.\d{1,3})x', attrs) and float(attrs[:-1]) > 0:
            descriptors.append(('x', float(attrs[:-1]), url))
    if len({kind for kind, _, _ in descriptors}) > 1:
        return []
    return sorted(descriptors, key=lambda entry: entry[1])


def select_candidate(candidates, width):
    if not candidates:
        return ''
    target = width if candidates[0][0] == 'w' else 1
    return next((url for _, size, url in candidates if size >= target), candidates[-1][2])


def picture_image(source, attrs, picture):
    fallback = image_url(source, attrs.get('src')) or image_url(source, attrs.get('data-src'))
    original = srcset_candidates(source, attrs.get('srcset') or attrs.get('data-srcset') or '')
    if fallback and original and original[0][0] == 'x' and all(size != 1 for _, size, _ in original):
        original = sorted([*original, ('x', 1, fallback)], key=lambda entry: entry[1])
    sources = []
    for query, kind, value in picture:
        if not kind or kind in IMAGE_TYPES:
            sources.append((query, srcset_candidates(source, value)))
    by_device = {}
    for device, width in WIDTHS.items():
        responsive = next((choices for query, choices in sources if choices and media_matches(query, width)), original)
        by_device[device] = select_candidate(responsive, width) or fallback
    primary = by_device['desktop'] or fallback or by_device['tablet'] or by_device['mobile']
    if not primary:
        return None
    variants = {device: url for device, url in by_device.items() if url and url != primary}
    return Image(primary, ' '.join((attrs.get('alt') or '')[:240].split()), variants=variants)
