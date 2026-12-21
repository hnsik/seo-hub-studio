"""Generate contrast-checked themes, save reusable presets and apply with backups."""
from colorsys import hls_to_rgb
from hashlib import sha256
from io import BytesIO
import json
from uuid import uuid4

import ai_content
import api_spend
import bulk_styles
from design_reconstruction import source_image
from import_styles import contrast
from responsive import FONTS
from storage import clean
from theme_tokens import decoration, PAINT

INSTRUCTIONS = """Предложи оригинальную тему сайта. Верни строго JSON-объект, без разметки и объяснений.
Поля background (фон сайта), gradient (второй цвет фона баннера), card (фон карточки), accent (фон кнопки
с белой надписью), text и paragraph — цвета #RRGGBB. Минимальный контраст текста и абзацев на всех трёх
поверхностях, а также кнопки с белой надписью — 4.5:1. Остальные обязательные поля: font (system, serif, mono),
radius (целое 0–48), shadow (none, soft, strong), effect (none, fade, slide, scale). Другие поля запрещены."""
PALETTE = ('background', 'accent', 'text', 'paragraph', 'card', 'gradient')


def create_tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS theme_presets (id TEXT PRIMARY KEY, name TEXT NOT NULL, body TEXT NOT NULL)')


def validate(raw):
    if (not isinstance(raw, dict) or set(raw) != {*PALETTE, 'font', 'shadow', 'radius', 'effect'}
            or not all(isinstance(raw[key], str) and PAINT.fullmatch(raw[key]) for key in PALETTE)
            or not isinstance(raw['font'], str) or raw['font'] not in FONTS):
        raise ValueError('Не удалось прочитать палитру или шрифт темы.')
    decor = decoration({key: raw[key] for key in ('gradient', 'card', 'shadow', 'radius', 'effect')})
    surfaces = [raw['background'], raw['card'], raw['gradient']]
    ratios = {key: min(contrast(raw[key], other) for other in surfaces) for key in ('text', 'paragraph')}
    ratios['button'] = contrast(raw['accent'], '#ffffff')
    if min(ratios.values()) < 4.5:
        raise ValueError('Контраст темы ниже 4,5:1. Выберите другую палитру или измените задание.')
    return dict(raw), decor, {key: round(number, 2) for key, number in ratios.items()}


def color(rgb):
    return '#' + ''.join(f'{n:02x}' for n in rgb)


def mix(a, b, proportion):
    return color(round(int(a[i:i+2], 16)*(1-proportion) + int(b[i:i+2], 16)*proportion) for i in (1, 3, 5))


def local_theme(text, colors):
    # Reproducible offline selection. Image and palette colours take precedence over text.
    digest = sha256(text.lower().encode()).digest()
    fallback = color(round(n*255) for n in hls_to_rgb(digest[0]/256, .5, .66))
    seed = colors[0] if colors else fallback
    secondary = colors[1] if len(colors) > 1 else seed
    base = colors[2] if len(colors) > 2 else secondary
    accent = next(tone for i in range(21) if contrast(
        tone := mix(seed, '#000000', i/20), '#ffffff') >= 4.5)
    return dict(background=mix(base, '#030611', .90), gradient=mix(secondary, '#101527', .74),
                card=mix(base, '#161925', .86), accent=accent, text='#f8fbff', paragraph='#d1dbea',
                font=('system', 'serif', 'mono')[digest[1] % 3], radius=6+digest[2] % 18,
                effect=('fade', 'slide', 'scale')[digest[3] % 3], shadow=('soft', 'strong')[digest[4] % 2])


def generate(store, data):
    project = bulk_styles.selected_projects(store, [data.get('project')])
    ident = next(iter(project))
    brief = {key: ai_content.text_field(data, key, limit) for key, limit in
             [('game', 140), ('description', 700), ('goal', 2000)]}
    palette = ai_content.text_field(data, 'palette', 120).replace(',', ' ').split()
    if len(palette) > 3 or any(not PAINT.fullmatch(value) for value in palette):
        raise ValueError('Укажите до трёх цветов #RRGGBB через пробел.')
    if data.get('image'):
        from PIL import Image
        with Image.open(BytesIO(source_image(data['image']))) as image:
            image.thumbnail((96, 96))
            reduced = image.convert('RGB').quantize(colors=8).convert('RGB')
            for _, rgb in sorted(reduced.getcolors(), reverse=True):
                shade = color(rgb)
                if len(palette) < 3 and shade not in palette:
                    palette.append(shade)
    if not palette and not any(brief.values()):
        raise ValueError('Добавьте текст, палитру, изображение или снимок.')
    if data.get('provider') == 'local':
        raw = local_theme(' '.join(brief.values()).strip() + ' '.join(palette), palette)
    else:
        provider, model, key, cap = ai_content.configuration(data)
        with api_spend.bind(store, ident, 'text', data):
            answer = ai_content.generate(provider, model, key, cap, INSTRUCTIONS,
                                         json.dumps(dict(brief, palette=palette), ensure_ascii=False))
        try:
            raw = json.loads(answer)
        except (ValueError, TypeError, RecursionError) as exc:
            raise ValueError('Провайдер вернул некорректное описание темы.') from exc
    theme, _, ratios = validate(raw)
    return dict(theme=theme, ratios=ratios, palette=palette)


def save(db, data):
    name = ai_content.text_field(data, 'name', 80)
    if not name:
        raise ValueError('Укажите название пресета.')
    theme, _, ratios = validate(data.get('theme'))
    ident = uuid4().hex
    db.execute('INSERT INTO theme_presets VALUES (?,?,?)', (ident, name, json.dumps(theme)))
    return dict(id=ident, name=name, theme=theme, ratios=ratios)


def presets(db):
    entries = []
    for row in db.execute('SELECT * FROM theme_presets ORDER BY rowid DESC'):
        theme, _, ratios = validate(json.loads(row['body']))
        entries.append(dict(id=row['id'], name=row['name'], theme=theme, ratios=ratios))
    return entries


def styled(project, raw):
    theme, decor, _ = validate(raw)
    style = dict(project.get('theme_style', {}), text_color=theme['text'], paragraph_color=theme['paragraph'],
                 font=theme['font'], decoration=decor)
    return clean(dict(project, theme_style=style, background=theme['background'], accent=theme['accent']))


def preview(store, data):
    projects = bulk_styles.selected_projects(store, data.get('projects'))
    return [(project, styled(project, data.get('theme'))) for project in projects.values()]


def apply(store, data):
    if data.get('confirmed') is not True:
        raise ValueError('Подтвердите применение темы к выбранным проектам.')
    changes = [(project, candidate) for project, candidate in preview(store, data) if clean(project) != candidate]
    if not changes:
        raise ValueError('Выбранная тема уже применяется.')
    return bulk_styles.commit(store, changes, 'theme_applied')
