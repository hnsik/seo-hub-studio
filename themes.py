"""Built-in and user palettes shared between local projects."""
from uuid import uuid4

from presets import GENERIC, THEMES
from render import HEX

def create_tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS palettes(id TEXT PRIMARY KEY, name TEXT NOT NULL, background TEXT NOT NULL, accent TEXT NOT NULL)')

def list_palettes(db):
    builtins = [(name, background, accent) for name, _, background, accent, _, _ in THEMES]
    builtins += [(name, background, accent) for name, background, accent, _ in GENERIC]
    result = [dict(id=f'builtin-{index}', name=name, background=background, accent=accent)
              for index, (name, background, accent) in enumerate(builtins)]
    result.extend(dict(row) for row in db.execute('SELECT * FROM palettes ORDER BY name,id'))
    return result

def save_palette(db, raw):
    name, background, accent = (raw.get(key) for key in ('name', 'background', 'accent'))
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValueError('Введите название палитры длиной до 120 символов.')
    if not all(isinstance(value, str) and HEX.fullmatch(value) for value in (background, accent)):
        raise ValueError('Используйте цвета в формате #RRGGBB.')
    palette = dict(id=uuid4().hex, name=name.strip(), background=background.lower(), accent=accent.lower())
    db.execute('INSERT INTO palettes VALUES (:id,:name,:background,:accent)', palette)
    return palette
