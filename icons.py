"""Built-in SVG symbols. Project data controls presentation and labels."""
from html import escape
import re

SYMBOLS = {
    'star': ('Звезда', '<path d="m12 3 2.7 5.7 6.3.8-4.6 4.5 1.2 6.3-5.6-3-5.6 3 1.2-6.3L3 9.5l6.3-.8Z"/>'),
    'check': ('Галочка', '<path d="m4.5 12 5 5 10-11"/>'),
    'info': ('Информация', '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/>'),
    'shield': ('Щит', '<path d="M12 3 4 6v5c0 4.6 3.4 7.7 8 10 4.6-2.3 8-5.4 8-10V6Z"/>'),
    'arrow': ('Стрелка', '<path d="M4 12h15m-6-6 6 6-6 6"/>'),
}


def icon_catalog():
    return {name: label for name, (label, _) in SYMBOLS.items()}


def clean_icon(raw):
    if not isinstance(raw, dict) or set(raw) - {'name', 'size', 'color'}:
        raise ValueError('Некорректные настройки значка.')
    name = raw.get('name', 'star')
    size = raw.get('size', 48)
    color = raw.get('color', '')
    if not isinstance(name, str) or name not in SYMBOLS or type(size) is not int or not 16 <= size <= 192:
        raise ValueError('Выберите значок и размер от 16 до 192 пикселей.')
    if not isinstance(color, str) or color and not re.fullmatch(r'#[0-9a-fA-F]{6}', color):
        raise ValueError('Укажите цвет значка в формате #RRGGBB.')
    settings = {'name': name, 'size': size}
    if color:
        settings['color'] = color
    return settings


def svg_icon(block):
    settings = block.get('icon', {})
    _, shape = SYMBOLS[settings.get('name', 'star')]
    size = settings.get('size', 48)
    stroke = settings.get('color', 'var(--accent)')
    label = block['alt'].strip()
    accessible = f'role="img" aria-label="{escape(label)}"' if label else 'aria-hidden="true"'
    return (f'<svg class="studio-icon" viewBox="0 0 24 24" width="{size}" height="{size}" fill="none" '
            f'stroke="{stroke}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
            f'focusable="false" {accessible}>{shape}</svg>')
