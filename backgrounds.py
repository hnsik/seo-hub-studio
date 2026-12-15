"""Local decorative layers, validated before generating responsive CSS."""
import re

from block_catalog import FIXED_ORDER_TYPES, HERO_TYPES

KINDS = {'solid': 'Цвет и затемнение', 'gradient': 'Градиент', 'image': 'Изображение', 'video': 'Видео MP4',
         'glow': 'Свечение', 'dust': 'Пыль', 'snow': 'Снег', 'sparks': 'Искры'}
POSITIONS = {'center': 'По центру', 'top': 'Сверху', 'bottom': 'Снизу', 'left': 'Слева', 'right': 'Справа'}
MOVEMENT = {'still': 'Без движения', 'drift': 'Плавное движение', 'parallax': 'Параллакс'}
FIT = {'cover': 'Заполнить', 'contain': 'Вписать'}
NUMBERS = {'opacity': (0, 100, 100), 'angle': (0, 360, 135), 'scale': (100, 180, 100),
           'depth': (0, 64, 24), 'duration': (1500, 20000, 5000), 'blur': (0, 16, 0),
           'brightness': (25, 175, 100), 'contrast': (25, 175, 100), 'saturation': (0, 175, 100)}
MAX_LAYERS = 5
IMAGE = re.compile(r'(?:[a-f0-9]{64}|crash|avia|pickaxe)\.(?:webp|png|jpg|avif|svg)\Z')
VIDEO = re.compile(r'[a-f0-9]{64}\.mp4\Z')
HEX = re.compile(r'#[0-9a-fA-F]{6}\Z')
PRESETS = {
    'Crash Miner': ('crash.webp', '#100820', '#351e56'),
    'Aviamasters': ('avia.webp', '#170e32', '#462968'),
    'Falling Pickaxe': ('pickaxe.webp', '#071b12', '#164632'),
}


def catalog():
    return dict(kinds=KINDS, positions=POSITIONS, movement=MOVEMENT, fit=FIT,
                bounds={**{key: list(value) for key, value in NUMBERS.items()}, 'middle_position': [1, 99, 50]}, limit=MAX_LAYERS,
                presets={name: [{'kind': 'image', 'asset': image}, {'kind': 'gradient', 'color': start,
                                  'end': end, 'opacity': 56}]
                         for name, (image, start, end) in PRESETS.items()})


def supports_background(kind):
    return kind not in (FIXED_ORDER_TYPES - HERO_TYPES) | {'divider', 'spacer'}


def clean_layers(raw):
    if not isinstance(raw, list) or len(raw) > MAX_LAYERS:
        raise ValueError('Допустимо до пяти фоновых слоёв на профиль.')
    result = []
    for entry in raw:
        if not isinstance(entry, dict) or set(entry) - {*NUMBERS, 'kind', 'color', 'end', 'middle', 'middle_position', 'asset', 'position',
                                                        'movement', 'fit', 'repeat'}:
            raise ValueError('Некорректные параметры фонового слоя.')
        layer = {}
        for key, choices in [('kind', KINDS), ('position', POSITIONS), ('movement', MOVEMENT), ('fit', FIT)]:
            value = entry.get(key, next(iter(choices)))
            if not isinstance(value, str) or value not in choices:
                raise ValueError('Проверьте вид, положение или движение фонового слоя.')
            layer[key] = value
        for key, default in [('color', '#201735'), ('end', '#7353aa')]:
            value = entry.get(key, default)
            if not isinstance(value, str) or not HEX.fullmatch(value):
                raise ValueError('Укажите цвет фона в формате #RRGGBB.')
            layer[key] = value
        if 'middle' in entry or 'middle_position' in entry:
            middle, stop = entry.get('middle'), entry.get('middle_position', 50)
            if (layer['kind'] != 'gradient' or not isinstance(middle, str) or not HEX.fullmatch(middle)
                    or type(stop) is not int or not 1 <= stop <= 99):
                raise ValueError('Проверьте промежуточный цвет и позицию градиента от 1 до 99%.')
            layer.update(middle=middle, middle_position=stop)
        for key, (minimum, maximum, default) in NUMBERS.items():
            value = entry.get(key, default)
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f'Параметр фона должен быть целым числом от {minimum} до {maximum}.')
            layer[key] = value
        asset = entry.get('asset', '')
        repeat = entry.get('repeat', False)
        pattern = VIDEO if layer['kind'] == 'video' else IMAGE
        if not isinstance(asset, str) or (asset and not pattern.fullmatch(asset)) or type(repeat) is not bool:
            raise ValueError('Укажите локальное медиа подходящего типа и корректный режим повторения.')
        if layer['kind'] in ('image', 'video'):
            layer['asset'] = asset
        if layer['kind'] == 'image':
            layer['repeat'] = repeat
        result.append(layer)
    return result


def background_assets(block, device=None):
    return (layer['asset'] for scope, profile in block.get('layout', {}).items() if device is None or scope == device
            for layer in profile.get('background', []) if layer.get('asset'))


def background_motion(block):
    return any(not profile.get('calm') and any(layer['movement'] == 'parallax'
               or (layer['kind'] == 'video' and layer.get('asset'))
               for layer in profile.get('background', [])) for profile in block.get('layout', {}).values())


def layer_css(layer, asset_url):
    kind = layer['kind']
    color = layer['color']
    if kind == 'solid':
        fill = f'background-color:{color};'
    elif kind == 'gradient':
        middle = f'{layer["middle"]} {layer["middle_position"]}%,' if 'middle' in layer else ''
        fill = f'background-image:linear-gradient({layer["angle"]}deg,{color},{middle}{layer["end"]});'
    elif kind == 'image':
        repeat = 'repeat' if layer['repeat'] else 'no-repeat'
        size = 'auto' if layer['repeat'] else layer['fit']
        fill = (f'background-image:url("{asset_url}");background-position:{layer["position"]};'
                f'background-size:{size};background-repeat:{repeat};') if asset_url else ''
    elif kind == 'video':
        fill = ''
    elif kind == 'glow':
        fill = f'background-image:radial-gradient(ellipse at {layer["position"]},{color},transparent 70%);'
    else:
        radius, tile = {'dust': (1, 45), 'snow': (2, 61), 'sparks': (1.5, 87)}[kind]
        fill = (f'background-image:radial-gradient(circle at 21% 37%,{color} {radius}px,transparent {radius + 1}px),'
                f'radial-gradient(circle at 72% 64%,{color} {radius}px,transparent {radius + 1}px);'
                f'background-size:{tile}px {tile + 9}px;')
    filters = [f'{function}({layer[key]}{unit})' for key, function, unit in
               [('blur', 'blur', 'px'), ('brightness', 'brightness', '%'),
                ('contrast', 'contrast', '%'), ('saturation', 'saturate', '%')]
               if layer[key] != NUMBERS[key][2]]
    opacity = f'opacity:{layer["opacity"]}%;' if layer['opacity'] != 100 else ''
    scale = f'scale:{layer["scale"]}%;' if layer['scale'] != 100 else ''
    filtering = f'filter:{" ".join(filters)};' if filters else ''
    return fill + opacity + scale + filtering
