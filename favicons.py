"""Build site icon files from validated local PNGs or a built-in vector symbol."""
from base64 import b64encode
import re
from struct import pack, unpack

from icons import SYMBOLS, svg_icon

SIZES = ('16', '32', '48', '180')
PNG = re.compile(r'[a-f0-9]{64}\.png\Z')


def clean_sizes(raw):
    if not isinstance(raw, dict) or set(raw) - set(SIZES):
        raise ValueError('Некорректный набор размеров favicon.')
    if any(not isinstance(value, str) or not PNG.fullmatch(value) for value in raw.values()):
        raise ValueError('Для каждого размера требуется локальный PNG.')
    return dict(raw)


def clean_vector(raw):
    if not isinstance(raw, dict) or set(raw) - {'symbol', 'color'}:
        raise ValueError('Некорректный значок favicon.')
    if not raw:
        return {}
    symbol, color = raw.get('symbol'), raw.get('color')
    if not isinstance(symbol, str) or symbol not in SYMBOLS:
        raise ValueError('Выберите значок favicon из списка.')
    if not isinstance(color, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', color):
        raise ValueError('Укажите цвет значка в формате #RRGGBB.')
    return dict(symbol=symbol, color=color)


def vector_svg(vector):
    markup = svg_icon({'alt': '', 'icon': {'name': vector['symbol'], 'size': 64, 'color': vector['color']}})
    return markup.replace('<svg ', '<svg xmlns="http://www.w3.org/2000/svg" ', 1).encode()


def png_size(data):
    if len(data) >= 24 and data[:8] == b'\x89PNG\r\n\x1a\n' and data[12:16] == b'IHDR':
        return unpack('>II', data[16:24])
    return None


def ico_file(images):
    entries = []
    offset = 6 + 16 * len(images)
    for size, data in images:
        entries.append(pack('<BBBBHHII', size, size, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    return pack('<HHH', 0, 1, len(images)) + b''.join(entries) + b''.join(data for _, data in images)


def site_icons(project, directory, find_asset):
    files = {}
    pictures = []
    variants = project.get('favicon_sizes', {})
    for name in SIZES:
        path = find_asset(variants.get(name, ''), directory)
        if not path:
            continue
        data = path.read_bytes()
        size = int(name)
        if png_size(data) != (size, size):
            continue
        if size == 180:
            files['apple-touch-icon.png'] = data
        else:
            files[f'favicon-{size}.png'] = data
            pictures.append((size, data))
    if pictures:
        files['favicon.ico'] = ico_file(pictures)
    vector = project.get('favicon_vector')
    if vector:
        files['favicon.svg'] = vector_svg(vector)
    elif pictures:
        size, data = pictures[-1]
        encoded = b64encode(data).decode('ascii')
        files['favicon.svg'] = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}">'
                                f'<image width="{size}" height="{size}" href="data:image/png;base64,{encoded}"/>'
                                '</svg>').encode()
    return files


def icon_links(files, prefix):
    tags = []
    if 'favicon.ico' in files:
        tags.append(f'<link rel="icon" type="image/x-icon" href="{prefix}favicon.ico">')
    for size in (16, 32, 48):
        name = f'favicon-{size}.png'
        if name in files:
            tags.append(f'<link rel="icon" type="image/png" sizes="{size}x{size}" href="{prefix}{name}">')
    if 'favicon.svg' in files:
        tags.append(f'<link rel="icon" type="image/svg+xml" sizes="any" href="{prefix}favicon.svg">')
    if 'apple-touch-icon.png' in files:
        tags.append(f'<link rel="apple-touch-icon" sizes="180x180" href="{prefix}apple-touch-icon.png">')
    return ''.join(tags)
