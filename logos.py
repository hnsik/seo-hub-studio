"""Local logo settings and safe markup for site headers."""
from html import escape
import re

from icons import SYMBOLS, svg_icon

HEIGHT = (16, 96)
HEADER_TYPES = {'header', 'sticky_header', 'mobile_header'}


def clean_logo(raw):
    if not isinstance(raw, dict) or set(raw) - {'text', 'alt', 'asset', 'symbol', 'height', 'color'}:
        raise ValueError('Некорректные параметры логотипа.')
    result = {}
    for key, limit in [('text', 100), ('alt', 160), ('asset', 80), ('symbol', 24), ('color', 7)]:
        value = raw.get(key, '')
        if not isinstance(value, str) or len(value) > limit:
            raise ValueError('Проверьте текст, описание и оформление логотипа.')
        if value.strip():
            result[key] = value.strip()
    if result.get('symbol') and result['symbol'] not in SYMBOLS:
        raise ValueError('Выберите значок из списка.')
    if result.get('color') and not re.fullmatch(r'#[0-9a-fA-F]{6}', result['color']):
        raise ValueError('Укажите цвет логотипа в формате #RRGGBB.')
    height = raw.get('height', 40)
    if type(height) is not int or not HEIGHT[0] <= height <= HEIGHT[1]:
        raise ValueError('Укажите высоту логотипа от 16 до 96 пикселей.')
    if not any(result.get(key) for key in ('text', 'asset', 'symbol')):
        return {}
    return dict(result, height=height)


def logo_markup(settings, image_url, fallback_name):
    text = settings.get('text', '')
    label = settings.get('alt') or fallback_name
    height = settings.get('height', 40)
    pieces = []
    if image_url:
        alt = '' if text else label
        pieces.append(f'<img src="{escape(image_url)}" alt="{escape(alt)}" height="{height}">')
    if settings.get('symbol'):
        icon = dict(name=settings['symbol'], size=height)
        if settings.get('color'):
            icon['color'] = settings['color']
        pieces.append(svg_icon({'icon': icon, 'alt': '' if text or image_url else label}))
    if text:
        pieces.append(f'<strong>{escape(text)}</strong>')
    if not pieces:
        return ''
    style = f'--logo-height:{height}px'
    if settings.get('color'):
        style += f';color:{settings["color"]}'
    return f'<span class="site-logo" style="{style}">{"".join(pieces)}</span>'
