"""Validated motion profiles and the local library of reusable animations."""
import json
from uuid import uuid4

EFFECTS = {
    'fade': ('Появление', 600),
    'recede': ('Затухание и возврат', 800),
    'slide': ('Сдвиг', 650),
    'scale': ('Масштаб', 600),
    'rotate': ('Поворот', 700),
    'float': ('Парение', 1800),
    'glow': ('Свечение', 1200),
    'pulse': ('Пульсация', 900),
    'gradient': ('Движение градиента', 2200),
}
TRIGGERS = {'load': 'При загрузке', 'scroll': 'При появлении в области просмотра', 'hover': 'При наведении и фокусе'}
DIRECTIONS = {'up': 'Снизу вверх', 'down': 'Сверху вниз', 'left': 'Справа налево', 'right': 'Слева направо'}
EASINGS = {'ease-out': 'Замедление', 'ease-in-out': 'Разгон и замедление', 'linear': 'Равномерно', 'ease-in': 'Разгон'}
NUMERIC = {'duration': (200, 10000), 'delay': (0, 5000), 'strength': (0, 100), 'amplitude': (0, 64), 'repeat': (1, 5)}


def catalog():
    return dict(effects={key: dict(label=label, duration=duration) for key, (label, duration) in EFFECTS.items()},
                triggers=TRIGGERS, directions=DIRECTIONS, easings=EASINGS,
                bounds={key: list(bounds) for key, bounds in NUMERIC.items()})


def clean_animation(raw):
    if not isinstance(raw, dict) or set(raw) - {*NUMERIC, 'effect', 'trigger', 'direction', 'easing'}:
        raise ValueError('Некорректные параметры анимации.')
    effect = raw.get('effect')
    if not isinstance(effect, str) or effect not in EFFECTS:
        raise ValueError('Выберите эффект из списка.')
    result = {'effect': effect}
    for key, options in [('trigger', TRIGGERS), ('direction', DIRECTIONS), ('easing', EASINGS)]:
        value = raw.get(key, next(iter(options)))
        if not isinstance(value, str) or value not in options:
            raise ValueError('Проверьте условие запуска, направление или плавность анимации.')
        result[key] = value
    defaults = dict(duration=EFFECTS[effect][1], delay=0, strength=60, amplitude=20, repeat=1)
    for key, (minimum, maximum) in NUMERIC.items():
        value = raw.get(key, defaults[key])
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError(f'Задайте целое число от {minimum} до {maximum} для параметров анимации.')
        result[key] = value
    return result


def watches_viewport(block):
    return any(not entry.get('calm') and entry.get('animation', {}).get('trigger') == 'scroll'
               for entry in block.get('layout', {}).values())


def animation_css(selector, animation, base_opacity):
    effect = animation['effect']
    strength = animation['strength'] / 100
    opacity = base_opacity / 100
    amount = animation['amplitude']
    x, y = {'up': (0, amount), 'down': (0, -amount), 'left': (amount, 0), 'right': (-amount, 0)}[animation['direction']]
    declarations = (
        f'--studio-base-opacity:{opacity:.3f};--studio-opacity:{opacity * (1 - strength * .75):.3f};'
        f'--studio-x:{x}px;--studio-y:{y}px;'
        f'--studio-scale:{1 - strength * .35:.3f};--studio-rotation:{amount}deg;'
        f'--studio-glow:{amount}px;animation:studio-{effect} {animation["duration"]}ms '
        f'{animation["easing"]} {animation["delay"]}ms {animation["repeat"]};'
    )
    if effect == 'gradient':
        declarations += 'background-size:200% 200%;'
    root = '.motion ' + selector
    trigger = animation['trigger']
    if trigger == 'hover':
        content = (f'{root}:focus-within{{{declarations}}}'
                   f'@media (hover:hover){{{root}:hover{{{declarations}}}}}')
    else:
        if trigger == 'scroll':
            root += '[data-motion-visible]'
        content = f'{root}{{{declarations}}}'
    return f'@media (prefers-reduced-motion:no-preference){{{content}}}'


def create_tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS animation_presets(id TEXT PRIMARY KEY, name TEXT NOT NULL, body TEXT NOT NULL)')


def list_presets(db):
    return [dict(id=row['id'], name=row['name'], animation=json.loads(row['body']))
            for row in db.execute('SELECT * FROM animation_presets ORDER BY name,id')]


def save_preset(db, raw):
    name = raw.get('name')
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValueError('Введите название пресета длиной до 120 символов.')
    animation = clean_animation(raw.get('animation'))
    ident = uuid4().hex
    db.execute('INSERT INTO animation_presets VALUES (?,?,?)', (ident, name.strip(), json.dumps(animation)))
    return dict(id=ident, name=name.strip(), animation=animation)
