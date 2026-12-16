"""Validated per-breakpoint block settings shared by preview, export and audits."""
import re

import theme_tokens

from animations import animation_css, clean_animation
from backgrounds import clean_layers
from block_catalog import FIXED_ORDER_TYPES, HERO_TYPES, MAX_CONTAINER_DEPTH

DEVICES = ('mobile', 'tablet', 'desktop')
QUERIES = {
    'mobile': '(max-width: 599px)',
    'tablet': '(min-width: 600px) and (max-width: 1023px)',
    'desktop': '(min-width: 1024px)',
}
ALIGNMENTS = ('left', 'center', 'right')
PLACEMENTS = {'left': 'start', 'center': 'center', 'right': 'end'}
CROPS = ('center', 'top', 'bottom', 'left', 'right')
CROP_RATIOS = {'square': '1/1', 'landscape': '16/9', 'portrait': '4/5', 'vertical': '9/16'}
FONTS = {'system': 'system-ui,sans-serif', 'serif': 'Georgia,serif', 'mono': 'ui-monospace,monospace'}
SHADOWS = {'none': 'none', 'soft': '0 4px 16px #0004', 'strong': '0 10px 28px #0008'}
COLORS = ('brand_color', 'tagline_color', 'overline_color', 'button_text_color', 'panel_from', 'panel_to', 'button_color', 'heading_color', 'text_color', 'background_color', 'border_color', 'gradient_from', 'gradient_to',
          'link_hover_color', 'link_focus_color')
FLAGS = ('auto_nav_hidden', 'tagline_hidden', 'tagline_inline', 'button_wide',
         'button_hidden', 'overline_hidden', 'hidden', 'calm', 'gradient', 'link_hover_underline', 'nav_stack', 'fit_media')
THEME_COLORS = ('text_color', 'paragraph_color', 'link_hover_color', 'link_focus_color')
NUMERIC = {
    'padding': (0, 128),
    'text_size': (14, 40),
    'heading_size': (18, 96),
    'panel_width': (15, 75),
    'panel_height': (60, 800),
    'panel_angle': (0, 360),
    'heading_line_height': (85, 240),
    'heading_spacing': (-4, 6),
    'button_height': (44, 80),
    'button_radius': (0, 64),
    'button_gap': (0, 128),
    'button_width': (44, 640),
    'button_size': (12, 32),
    'brand_size': (12, 64),
    'tagline_size': (10, 36),
    'tagline_gap': (0, 32),
    'copy_width': (30, 100),
    'copy_inset': (0, 70),
    'overline_size': (10, 36),
    'overline_spacing': (-2, 8),
    'columns': (1, 4),
    'video_width': (25, 100),
    'bar_padding': (4, 20),
    'bar_opacity': (85, 100),
    'bar_max_width': (320, 599),
    'bar_scroll': (0, 4000),
    'order': (1, 100),
    'width': (20, 100),
    'min_width': (0, 1600),
    'max_width': (160, 1600),
    'height': (80, 1600),
    'min_height': (0, 800),
    'max_height': (80, 1600),
    'margin_block': (0, 128),
    'padding_inline': (0, 64),
    'border_radius': (0, 64),
    'line_height': (100, 240),
    'letter_spacing': (-2, 6),
    'border_width': (0, 8),
    'opacity': (10, 100),
    'relative_offset': (-128, 128),
    'sticky_offset': (0, 256),
    'gradient_angle': (0, 360),
}
BLOCK_LENGTHS = {
    'max_width': 'max-width',
    'height': 'height',
    'min_height': 'min-height',
    'max_height': 'max-height',
    'margin_block': 'margin-block',
    'padding_inline': 'padding-inline',
    'border_radius': 'border-radius',
}


def clean_colors(raw, keys):
    colors = {}
    for key in keys:
        color = raw.get(key, '')
        if not isinstance(color, str) or color and not re.fullmatch(r'#[0-9a-fA-F]{6}', color):
            raise ValueError('Укажите цвет в формате #RRGGBB.')
        if color:
            colors[key] = color
    return colors


def clean_theme_style(raw):
    if not isinstance(raw, dict) or set(raw) - {*THEME_COLORS, 'font', 'device_colors', 'decoration'}:
        raise ValueError('Некорректные глобальные стили сайта.')
    settings = clean_colors(raw, THEME_COLORS)
    if 'decoration' in raw:
        settings['decoration'] = theme_tokens.decoration(raw['decoration'])
    profiles = raw.get('device_colors', {})
    if not isinstance(profiles, dict) or set(profiles) - {'mobile', 'tablet'}:
        raise ValueError('Выберите профиль смартфона или планшета для цветов сайта.')
    keys = ('background_color', 'text_color', 'paragraph_color')
    for device, palette in profiles.items():
        if not isinstance(palette, dict) or set(palette) - set(keys):
            raise ValueError('Некорректные цвета профиля.')
        colors = clean_colors(palette, keys)
        if colors:
            settings.setdefault('device_colors', {})[device] = colors
    font = raw.get('font', '')
    if font not in ('', *FONTS):
        raise ValueError('Некорректное семейство шрифтов.')
    if font:
        settings['font'] = font
    return settings


def clean_layout(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict) or set(raw) - set(DEVICES):
        raise ValueError('Некорректные настройки адаптивности.')
    result = {}
    keys = {*NUMERIC, *COLORS, *FLAGS, 'align', 'image', 'crop', 'crop_ratio', 'placement', 'font', 'shadow', 'weight',
            'position', 'animation', 'background', 'table_phone', 'overline_align', 'heading_align', 'heading_font', 'heading_weight', 'brand_weight', 'tagline_weight', 'panel_edge'}
    for device, entry in raw.items():
        if not isinstance(entry, dict) or set(entry) - keys:
            raise ValueError('Некорректный параметр адаптивности.')
        settings = {}
        if 'animation' in entry:
            settings['animation'] = clean_animation(entry['animation'])
        if 'background' in entry and (layers := clean_layers(entry['background'])):
            settings['background'] = layers
        for key, (minimum, maximum) in NUMERIC.items():
            value = entry.get(key)
            if value is None:
                continue
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f'Параметр {key} должен быть целым числом от {minimum} до {maximum}.')
            settings[key] = value
        for axis in ('width', 'height'):
            low, high = settings.get('min_' + axis), settings.get('max_' + axis)
            if low is not None and high is not None and low > high:
                raise ValueError('Минимальный размер должен быть меньше максимального или равен ему.')
        for key in FLAGS:
            value = entry.get(key, False)
            if type(value) is not bool:
                raise ValueError('Некорректный переключатель адаптивности.')
            if value:
                settings[key] = True
        for key, choices in (('align', ALIGNMENTS), ('overline_align', ALIGNMENTS), ('heading_align', ALIGNMENTS), ('crop', CROPS), ('crop_ratio', tuple(CROP_RATIOS)),
                             ('placement', ALIGNMENTS), ('panel_edge', ('left', 'right', 'top', 'bottom'))):
            value = entry.get(key, '')
            if value not in ('', *choices):
                raise ValueError('Некорректное выравнивание или кадрирование.')
            if value:
                settings[key] = value
        settings.update(clean_colors(entry, COLORS))
        table_phone = entry.get('table_phone', '')
        if table_phone not in ('', 'fit', 'scroll'):
            raise ValueError('Выберите режим мобильной таблицы.')
        if table_phone:
            settings['table_phone'] = table_phone
        weights = ('400', '500', '600', '700', '800', '900')
        for key, choices in (('brand_weight', weights), ('tagline_weight', weights), ('font', FONTS), ('heading_font', FONTS), ('shadow', SHADOWS),
                             ('heading_weight', weights), ('weight', ('400', '500', '600', '700')),
                             ('position', ('relative', 'sticky'))):
            value = entry.get(key, '')
            if value not in ('', *choices):
                raise ValueError('Некорректное значение оформления блока.')
            if value:
                settings[key] = value
        image = entry.get('image', '')
        if not isinstance(image, str) or len(image) > 80:
            raise ValueError('Некорректное имя адаптивного изображения.')
        if image:
            settings['image'] = image
        if settings:
            result[device] = settings
    return result


def visible(block, device):
    return not block.get('layout', {}).get(device, {}).get('hidden', False)


def clean_container_layouts(raw, blocks):
    if not isinstance(raw, dict) or len(raw) > 100 * MAX_CONTAINER_DEPTH:
        raise ValueError('Некорректные настройки контейнеров.')
    used = {ident for block in blocks for ident in block.get('containers', [])}
    result = {}
    for ident, layout in raw.items():
        if not isinstance(ident, str) or not re.fullmatch(r'[a-f0-9]{32}', ident):
            raise ValueError('Некорректный идентификатор контейнера.')
        if ident not in used:
            continue
        if not isinstance(layout, dict) or set(layout) - set(DEVICES):
            raise ValueError('Некорректный профиль контейнера.')
        settings = {}
        for device, entry in layout.items():
            if not isinstance(entry, dict) or set(entry) - {'mode', 'gap', 'align', 'columns', 'direction'}:
                raise ValueError('Некорректные параметры раскладки контейнера.')
            mode = entry.get('mode')
            gap, align = entry.get('gap', 12), entry.get('align', 'stretch')
            if (mode not in ('grid', 'flex') or type(gap) is not int or not 0 <= gap <= 64
                    or align not in ('stretch', 'start', 'center', 'end')):
                raise ValueError('Проверьте раскладку, расстояние и выравнивание контейнера.')
            profile = dict(mode=mode, gap=gap, align=align)
            if mode == 'grid':
                columns = entry.get('columns', 2)
                if type(columns) is not int or not 1 <= columns <= 4 or 'direction' in entry:
                    raise ValueError('Укажите от одной до четырёх колонок.')
                profile['columns'] = columns
            else:
                direction = entry.get('direction', 'row')
                if direction not in ('row', 'column') or 'columns' in entry:
                    raise ValueError('Выберите направление Flexbox.')
                profile['direction'] = direction
            settings[device] = profile
        if settings:
            result[ident] = settings
    return result


def container_styles(layouts):
    output = []
    for device, query in QUERIES.items():
        rules = []
        for ident, layout in layouts.items():
            if device not in layout:
                continue
            settings = layout[device]
            selector = f'[data-container="{ident}"]'
            rule = (f'display:{settings["mode"]};gap:{settings["gap"]}px;align-items:{settings["align"]};'
                    'width:min(1160px,calc(100% - 36px));margin-inline:auto;')
            if settings['mode'] == 'grid':
                rule += f'grid-template-columns:repeat({settings["columns"]},minmax(0,1fr));'
            else:
                rule += f'flex-direction:{settings["direction"]};flex-wrap:wrap;'
                if settings['direction'] == 'row':
                    rules.append(f'{selector}>:is([data-block],[data-container]){{flex:1 1 min(16rem,100%)}}')
            rules.append(f'{selector}{{{rule}}}')
            rules.append(f'{selector}>:is([data-block],[data-container]){{width:100%;min-width:0;margin-inline:0}}')
        if rules:
            output.append(f'@media {query}{{{"".join(rules)}}}')
    return ''.join(output)


def block_appearance(selector, settings, content_block):
    box = []
    text = []
    if 'font' in settings:
        box.append(f'font-family:{FONTS[settings["font"]]}')
    if 'text_color' in settings:
        box.append(f'color:{settings["text_color"]}')
        text.append('color:inherit')
    if 'weight' in settings:
        text.append(f'font-weight:{settings["weight"]}')
    if 'letter_spacing' in settings:
        text.append(f'letter-spacing:{settings["letter_spacing"]}px')
    if content_block:
        if 'background_color' in settings:
            box.append(f'background-color:{settings["background_color"]}')
        if settings.get('gradient'):
            angle = settings.get('gradient_angle', 135)
            start = settings.get('gradient_from', 'var(--bg)')
            end = settings.get('gradient_to', 'var(--accent)')
            box.append(f'background-image:linear-gradient({angle}deg,{start},{end})')
        if 'border_width' in settings:
            color = settings.get('border_color', 'currentColor')
            box.append(f'border:{settings["border_width"]}px solid {color}')
        if 'shadow' in settings:
            box.append(f'box-shadow:{SHADOWS[settings["shadow"]]}')
        if 'opacity' in settings:
            box.append(f'opacity:{settings["opacity"]}%')
        position = settings.get('position')
        if position == 'relative':
            box.append(f'position:relative;inset-block-start:{settings.get("relative_offset", 0)}px')
        elif position == 'sticky':
            box.append(f'position:sticky;inset-block-start:{settings.get("sticky_offset", 0)}px;align-self:start;z-index:1')
    rules = []
    if box:
        rules.append(f'{selector}{{{";".join(box)}}}')
    if text:
        rules.append(f'{selector} :is(p,li,dt,dd,td,th,summary,figcaption,h1,h2,h3),{selector}>.wrap>strong'
                     f'{{{";".join(text)}}}')
    heading = []
    for key, prop, unit in [('heading_color', 'color', ''), ('heading_align', 'text-align', ''),
                            ('heading_weight', 'font-weight', ''), ('heading_spacing', 'letter-spacing', 'px'),
                            ('heading_line_height', 'line-height', '%')]:
        if key in settings:
            heading.append(f'{prop}:{settings[key]}{unit}')
    if 'heading_font' in settings:
        heading.append('font-family:' + FONTS[settings['heading_font']])
    if heading:
        rules.append(f'{selector} :is(h1,h2,h3){{{";".join(heading)}}}')
    return rules


def panel_styles(frame, settings):
    edge = settings['panel_edge']
    start = settings.get('panel_from', 'var(--accent)')
    end = settings.get('panel_to', start)
    angle = settings.get('panel_angle', 135)
    horizontal = edge in ('left', 'right')
    size = f'{settings.get("panel_width", 50)}%' if horizontal else f'{settings.get("panel_height", 240)}px'
    tracks = [size, 'minmax(0,1fr)']
    areas = ['art', 'copy']
    if edge in ('right', 'bottom'):
        tracks.reverse()
        areas.reverse()
    template = 'columns' if horizontal else 'rows'
    cells = (' ' if horizontal else '" "').join(areas)
    height = settings.get('min_height', 0)
    return [
        f'{frame}{{display:grid;grid-template-{template}:{" ".join(tracks)};grid-template-areas:"{cells}";'
        f'min-height:{height}px}}',
        f'{frame}::before{{content:"";grid-area:art;background:linear-gradient({angle}deg,{start},{end});z-index:0}}',
        f'{frame}::after{{content:none}}',
        f'{frame}>.wrap{{grid-area:copy;min-width:0;min-height:0;align-self:center}}',
        f'{frame} p{{max-width:none}}',
        f'{frame}>img,{frame}>.adaptive-picture,{frame}>.adaptive-picture>img'
        '{grid-area:art;position:relative;inset:auto;width:100%;height:100%;min-width:0;min-height:0;object-fit:contain;z-index:1}',
    ]


def header_detail_styles(frame, settings):
    rules = []
    brand = f'header{frame}>.wrap>.header-brand'
    for part, target in [('brand', 'strong'), ('tagline', 'small')]:
        css = []
        for field, prop, unit in [('size', 'font-size', 'px'), ('weight', 'font-weight', ''), ('color', 'color', '')]:
            key = f'{part}_{field}'
            if key in settings:
                css.append(f'{prop}:{settings[key]}{unit}')
        if part == 'tagline':
            if settings.get('tagline_hidden'):
                css.append('display:none')
            elif settings.get('tagline_inline'):
                css.append('display:inline;margin-inline-start:.35em')
            elif 'tagline_gap' in settings:
                css.append(f'margin-top:{settings["tagline_gap"]}px')
        if css:
            rules.append(f'{brand}>{target}{{{";".join(css)}}}')
    if settings.get('auto_nav_hidden'):
        rules.append(f'header{frame}>.wrap>nav[data-auto-nav]{{display:none}}')
    return rules


def hero_detail_styles(frame, settings):
    rules = []
    for part, target, options in [
        ('overline', '.hero-overline', [('overline_color', 'color', ''), ('overline_size', 'font-size', 'px'),
                                       ('overline_spacing', 'letter-spacing', 'px'), ('overline_align', 'text-align', '')]),
        ('button', '.cta', [('button_color', 'background-color', ''), ('button_text_color', 'color', ''),
                            ('button_radius', 'border-radius', 'px'), ('button_size', 'font-size', 'px')]),
    ]:
        css = [f'{prop}:{settings[name]}{unit}' for name, prop, unit in options if name in settings]
        if part == 'button' and (settings.get('button_wide') or 'button_width' in settings):
            width = '100%' if settings.get('button_wide') else f'{settings["button_width"]}px'
            css.extend([f'width:{width}', 'max-width:100%', 'text-align:center', 'justify-content:center',
                        'padding-inline:10px', 'overflow-wrap:anywhere'])
        if settings.get(part + '_hidden'):
            css.append('display:none')
        if css:
            rules.append(f'{frame}>.wrap>{target}{{{";".join(css)}}}')
    if 'button_gap' in settings and not settings.get('button_hidden'):
        rules.append(f'{frame}>.wrap>:is(h1,p):has(+.cta){{margin-bottom:{settings["button_gap"]}px}}')
    return rules


def frame_styles(selector, settings, kind):
    rules = []
    if kind == 'header':
        rules.extend(header_detail_styles(selector, settings))
    if kind == 'header' and 'background_color' in settings:
        rules.append(f'header{selector}{{background:{settings["background_color"]}}}')
    frame = selector + ('.hero' if kind in HERO_TYPES else '')
    lengths = []
    for key in ('padding_inline', 'min_height', 'max_width'):
        if key in settings:
            lengths.append(f'{BLOCK_LENGTHS[key]}:{settings[key]}px')
    if 'padding_inline' in settings:
        lengths.append('width:100%')
        if 'max_width' not in settings:
            lengths.append('max-width:1160px')
    if kind == 'hero' and not settings.get('panel_edge') and 'copy_width' in settings:
        offset = min(settings.get('copy_inset', 0), 100 - settings['copy_width'])
        lengths.extend([f'width:{settings["copy_width"]}%', f'margin-left:{offset}%', 'margin-right:auto'])
    if lengths:
        rules.append(f'{frame}>.wrap{{{";".join(lengths)}}}')
    if kind == 'hero' and not settings.get('hidden'):
        rules.extend(hero_detail_styles(frame, settings))
        if settings.get('panel_edge'):
            rules.extend(panel_styles(frame, settings))
    if kind in HERO_TYPES:
        if 'border_radius' in settings:
            rules.append(f'{frame}{{border-radius:{settings["border_radius"]}px}}')
        if 'min_height' in settings:
            rules.append(f'{frame}:not(:has(img,video)) p{{max-width:none}}')
        if settings.get('background'):
            rules.append(f'{frame}:not(:has(img,video))::after{{content:none}}')
    return rules


def link_states(selector, settings):
    rules = []
    hover = []
    if 'link_hover_color' in settings:
        hover.append(f'color:{settings["link_hover_color"]}')
    if settings.get('link_hover_underline'):
        hover.append('text-decoration:underline')
    if hover:
        rules.append(f'@media (hover: hover){{{selector} a[href]:hover{{{";".join(hover)}}}}}')
    if 'link_focus_color' in settings:
        rules.append(f'{selector} a[href]:focus-visible{{outline:2px solid {settings["link_focus_color"]};'
                     'outline-offset:3px}')
    return rules


def theme_styles(settings):
    variables = []
    if 'font' in settings:
        variables.append(f'--site-font:{FONTS[settings["font"]]}')
    if 'text_color' in settings:
        variables.append(f'--site-text:{settings["text_color"]}')
    if 'paragraph_color' in settings:
        variables.append(f'--site-paragraph:{settings["paragraph_color"]}')
    root = f':root{{{";".join(variables)}}}' if variables else ''
    color_variables = {'background_color': '--bg', 'text_color': '--site-text', 'paragraph_color': '--site-paragraph'}
    for device, palette in settings.get('device_colors', {}).items():
        declarations = ';'.join(f'{color_variables[key]}:{value}' for key, value in palette.items())
        root += f'@media {QUERIES[device]}{{:root{{{declarations}}}}}'
    return root + theme_tokens.css(settings.get('decoration')) + ''.join(link_states('.site', settings))


def styles(blocks):
    output = []
    for device, query in QUERIES.items():
        rules = []
        narrow_rules = []
        for block in blocks:
            settings = block.get('layout', {}).get(device, {})
            if not settings:
                continue
            selector = f'[data-block="{block["id"]}"]'
            if settings.get('hidden'):
                rules.append(f'{selector}{{display:none}}')
            if 'padding' in settings:
                rules.append(f'{selector}:not(.hero):not(.mobile_cta),{selector}.hero>.wrap'
                             f'{{padding-block:{settings["padding"]}px}}')
            if 'align' in settings:
                rules.append(f'{selector}{{text-align:{settings["align"]}}}')
            if 'text_size' in settings:
                rules.append(f'{selector} :is(p,li,dt,dd,td,th,summary){{font-size:{settings["text_size"]}px}}')
            if 'heading_size' in settings:
                rules.append(f'{selector} :is(h1,h2,h3){{font-size:{settings["heading_size"]}px}}')
            if 'line_height' in settings:
                rules.append(f'{selector} :is(h1,h2,h3,p,li,dt,dd,td,th,summary)'
                             f'{{line-height:{settings["line_height"]}%}}')
            content_block = block['kind'] not in FIXED_ORDER_TYPES and block['kind'] != 'divider'
            if block['kind'] in HERO_TYPES or block['kind'] == 'header':
                rules.extend(frame_styles(selector, settings, block['kind']))
            if content_block:
                lengths = ''.join(f'{prop}:{settings[key]}px;' for key, prop in BLOCK_LENGTHS.items() if key in settings)
                if 'width' in settings:
                    lengths += f'width:{settings["width"]}%;margin-inline:auto;'
                if 'min_width' in settings:
                    lengths += f'min-width:min(100%,{settings["min_width"]}px);'
                if 'height' in settings or 'max_height' in settings:
                    lengths += 'overflow-y:auto;'
                if lengths:
                    rules.append(f'{selector}{{{lengths}}}')
            rules.extend(block_appearance(selector, settings, content_block))
            rules.extend(link_states(selector, settings))
            if 'button_height' in settings:
                rules.append(f'{selector} .cta{{min-height:{settings["button_height"]}px}}')

            mobile_cta = device == 'mobile' and block['kind'] == 'mobile_cta'
            if 'placement' in settings:
                placement = PLACEMENTS[settings['placement']]
                if mobile_cta:
                    rules.append(f'{selector}{{justify-content:{placement}}}')
                else:
                    rules.append(f'{selector} :is(nav,nav ul,nav ol){{justify-content:{placement}}}')
                    rules.append(f'{selector} nav :is(ul,ol){{width:100%}}')
                    rules.append(f'header{selector} nav:first-of-type{{flex:1 1 auto}}')
            if mobile_cta:
                extra = settings.get('button_height', 44) - 44 + max(0, 2 * (settings.get('bar_padding', 8) - 8))
                rules.append(f'.site.has-mobile-cta:has({selector}){{--mobile-cta-extra:{extra}px}}')
                if 'bar_padding' in settings:
                    rules.append(f'{selector}{{--mobile-cta-padding:{settings["bar_padding"]}px}}')
                if 'bar_opacity' in settings:
                    rules.append(f'{selector}{{--mobile-cta-opacity:{settings["bar_opacity"]}%}}')
                max_width = settings.get('bar_max_width', 599)
                if max_width < 599:
                    narrow_rules.append(
                        f'@media (min-width: {max_width + 1}px) and (max-width: 599px){{'
                        f'{selector}{{display:none}}.site.has-mobile-cta:has({selector})'
                        '{padding-block-end:var(--site-safe-bottom)}}')
                if 'button_color' in settings:
                    rules.append(f'{selector} .cta{{--accent:{settings["button_color"]};'
                                 'background:color-mix(in srgb,var(--accent),#151025 60%)}')
            if 'columns' in settings:
                rules.append(f'{selector} .cards,{selector}.gallery:not(.carousel,.image_comparison) .image-strip'
                             f'{{grid-template-columns:repeat({settings["columns"]},minmax(0,1fr))}}')
            if settings.get('nav_stack'):
                rules.append(f'{selector} nav,{selector} nav :is(ul,ol)'
                             '{display:flex;flex-direction:column;align-items:stretch;gap:4px}')
                rules.append(f'{selector} nav a{{display:flex;align-items:center;min-height:44px;overflow-wrap:anywhere}}')
            if settings.get('fit_media'):
                rules.append(f'{selector} :is(img,video){{max-width:100%;height:auto;object-fit:contain}}')
            if settings.get('table_phone') == 'fit':
                rules.append(f'{selector} .table-scroll table{{width:100%;min-width:0;table-layout:fixed}}'
                             f'{selector} :is(td,th){{min-width:0;overflow-wrap:anywhere}}')
            elif settings.get('table_phone') == 'scroll':
                rules.append(f'{selector} .table-scroll{{overflow-x:auto;overscroll-behavior-inline:contain}}')
            if 'video_width' in settings and block['kind'] != 'background_video':
                rules.append(f'{selector} video{{width:{settings["video_width"]}%}}')
            if 'crop' in settings:
                rules.append(f'{selector} img{{object-position:{settings["crop"]}}}')
            if 'crop_ratio' in settings:
                ratio = CROP_RATIOS[settings['crop_ratio']]
                width = '' if block['kind'] in HERO_TYPES else 'width:100%;'
                fit = 'contain' if settings.get('fit_media') else 'cover'
                rules.append(f'{selector} img{{{width}height:auto;aspect-ratio:{ratio};object-fit:{fit}}}')
            if settings.get('calm'):
                rules.append(f'.motion {selector} img,.motion {selector} .cta,.motion {selector}::before'
                             '{animation:none;transition:none}')
            elif 'animation' in settings:
                rules.append(animation_css(selector, settings['animation'],
                                           settings.get('opacity', 100) if content_block else 100))
        if rules:
            output.append(f'@media {query}{{{"".join(rules)}}}')
            output.extend(narrow_rules)
    return ''.join(output)
