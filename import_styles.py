"""Translate a small set of literal inline CSS values into editor fields."""
import re

from responsive import NUMERIC


def probe_key(position):
    return f'{position[0]}:{position[1]}'


def declarations(style):
    style = style[:4096]
    try:
        import tinycss2
    except ImportError:
        return {key.strip().lower(): value.strip().lower() for part in style.split(';')
                for key, separator, value in [part.partition(':')] if separator}
    result = {}
    important = set()
    for item in tinycss2.parse_declaration_list(style, skip_comments=True, skip_whitespace=True):
        if item.type == 'declaration' and (item.important or item.lower_name not in important):
            result[item.lower_name] = tinycss2.serialize(item.value).strip().lower()
            if item.important:
                important.add(item.lower_name)
    return result


def color(value):
    if re.fullmatch(r'#[0-9a-f]{6}', value):
        return value
    if re.fullmatch(r'#[0-9a-f]{3}', value):
        return '#' + ''.join(char * 2 for char in value[1:])
    match = re.fullmatch(r'rgb\(\s*(\d{1,3})(?:\s*,\s*|\s+)(\d{1,3})(?:\s*,\s*|\s+)(\d{1,3})\s*\)', value)
    if match:
        channels = [int(channel) for channel in match.groups()]
        if all(channel <= 255 for channel in channels):
            return '#' + ''.join(f'{channel:02x}' for channel in channels)
    return ''


def luminance(value):
    channels = [int(value[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    corrected = [channel / 12.92 if channel <= .04045 else ((channel + .055) / 1.055) ** 2.4 for channel in channels]
    return sum(channel * weight for channel, weight in zip(corrected, (.2126, .7152, .0722)))


def contrast(foreground, background):
    lighter, darker = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (lighter + .05) / (darker + .05)


def font_family(value):
    fonts = {'system-ui': 'system', 'sans-serif': 'system', 'serif': 'serif', 'monospace': 'mono'}
    return next((fonts[family.strip()] for family in reversed(value.split(',')) if family.strip() in fonts), '')


def page_appearance(style, fallback):
    values = declarations(style)
    background = color(values.get('background-color', '')) or color(values.get('background', ''))
    foreground = color(values.get('color', ''))
    if background and contrast(foreground or '#dedaf0', background) < 4.5:
        background = ''
    background = background or fallback
    theme = {}
    if foreground and contrast(foreground, background) >= 4.5:
        theme.update(text_color=foreground, paragraph_color=foreground)
    if font := font_family(values.get('font-family', '')):
        theme['font'] = font
    return background, theme


def pixels(result, values, property_name, field):
    match = re.fullmatch(r'(0|-?\d{1,4}(?:\.\d{1,8})?px)', values.get(property_name, ''))
    if match:
        value = round(float(match[1].removesuffix('px')))
        low, high = NUMERIC[field]
        if low <= value <= high:
            result[field] = value


DIRECTIONS = {'top': 0, 'right': 90, 'bottom': 180, 'left': 270,
              'top right': 45, 'bottom right': 135, 'bottom left': 225, 'top left': 315}


def gradient_fill(value):
    """Only literal, opaque gradients that can be represented by editor controls."""
    if not (value.startswith('linear-gradient(') and value.endswith(')')):
        return {}
    parts = re.split(r',\s*(?=#|rgb\()', value[16:-1].strip())
    angle = 180
    if parts[0].startswith('to '):
        angle = DIRECTIONS.get(parts.pop(0)[3:].strip())
        if angle is None:
            return {}
    elif parts[0].endswith('deg'):
        direction = parts.pop(0)[:-3]
        if not re.fullmatch(r'-?\d{1,3}(?:\.\d{1,6})?', direction):
            return {}
        angle = round(float(direction)) % 360
    if len(parts) not in (2, 3):
        return {}
    colors = []
    middle = 50
    for index, part in enumerate(parts):
        match = re.fullmatch(r'(#[a-f0-9]{3,6}|rgb\([^()]*\))(?:\s+(\d{1,3}(?:\.\d{1,6})?)%)?', part.strip())
        if not match or not (shade := color(match[1])):
            return {}
        colors.append(shade)
        if match[2] is not None:
            stop = float(match[2])
            if index == 0 and stop != 0 or index == len(parts)-1 and stop != 100:
                return {}
            if index == 1 and len(parts) == 3:
                middle = round(stop)
                if not 1 <= middle <= 99:
                    return {}
    result = dict(gradient=True, gradient_angle=angle, gradient_from=colors[0], gradient_to=colors[-1])
    if len(colors) == 3:
        result.update(gradient_middle=colors[1], gradient_stop=middle)
    return result


def panel_style(values):
    edge = values.get('--studio-panel-edge', '')
    size = values.get('--studio-panel-size', '')
    if edge not in ('left', 'right', 'top', 'bottom') or not re.fullmatch(r'[0-9]{1,3}', size):
        return {}
    field = 'panel_width' if edge in ('left', 'right') else 'panel_height'
    low, high = NUMERIC[field]
    if not low <= int(size) <= high:
        return {}
    fields = {'panel_edge': edge, field: int(size)}
    fill = values.get('--studio-panel-fill', '')
    if shade := color(fill):
        return dict(fields, panel_from=shade, panel_to=shade)
    gradient = gradient_fill(fill)
    if gradient and 'gradient_middle' not in gradient:
        return dict(fields, panel_from=gradient['gradient_from'], panel_to=gradient['gradient_to'],
                    panel_angle=gradient['gradient_angle'])
    return {}


def padding(result, values):
    # Preserve symmetric axes directly. The editor has one value per axis.
    parts = values.get('padding', '').split()
    if 1 <= len(parts) <= 4:
        top, right = parts[0], parts[1] if len(parts) > 1 else parts[0]
        vertical = (top, parts[2] if len(parts) > 2 else top)
        inline = (right, parts[3] if len(parts) > 3 else right)
    else:
        vertical = inline = ()
    for key, pair, target in [('padding-block', vertical, 'padding'), ('padding-inline', inline, 'padding_inline')]:
        axis = values.get(key, '').split() or pair
        if not 1 <= len(axis) <= 2:
            continue
        numbers = []
        for raw in axis:
            converted = {}
            pixels(converted, {'p': raw}, 'p', target)
            if target not in converted:
                break
            numbers.append(converted[target])
        else:
            result[target] = round(sum(numbers) / len(numbers))


def box_appearance(style):
    result = {}
    values = declarations(style)
    if background := color(values.get('background-color', '')) or color(values.get('background', '')):
        result['background_color'] = background
    result.update(gradient_fill(values.get('background-image') or values.get('background', '')))
    padding(result, values)
    pixels(result, values, 'border-radius', 'border_radius')
    pixels(result, values, 'max-width', 'max_width')
    pixels(result, values, 'min-height', 'min_height')
    pixels(result, values, 'border-width', 'border_width')
    if result.get('border_width') and (border := color(values.get('border-color', ''))):
        result['border_color'] = border
    return result


def nested_box(parent, child):
    """Flatten transparent wrappers while keeping the nearest actual paint and spacing."""
    merged = {}
    for device in parent.keys() | child.keys():
        settings = parent.get(device, {}).copy()
        own = child.get(device, {})
        if 'background_color' in own or own.get('gradient'):
            for key in list(settings):
                if key == 'background_color' or key.startswith('gradient'):
                    del settings[key]
        for key, value in own.items():
            if value == 0 and key in ('padding', 'padding_inline', 'border_radius', 'min_height', 'border_width') and key in settings:
                continue
            settings[key] = value
        if settings:
            merged[device] = settings
    return merged


def copy_layout(values):
    width = values.get('--studio-copy-width', '')
    inset = values.get('--studio-copy-inset', '')
    if re.fullmatch(r'[0-9]{1,3}%', width) and re.fullmatch(r'[0-9]{1,3}%', inset):
        width, inset = int(width[:-1]), int(inset[:-1])
        if 30 <= width <= 100 and inset + width <= 100:
            return dict(copy_width=width, copy_inset=inset)
    return {}


def brand_style(style, part='brand'):
    values = declarations(style)
    settings = {}
    if foreground := color(values.get('color', '')):
        settings[part + '_color'] = foreground
    pixels(settings, values, 'font-size', part + '_size')
    if values.get('font-weight') in {'400', '500', '600', '700', '800', '900'}:
        settings[part + '_weight'] = values['font-weight']
    if part == 'tagline':
        if values.get('display') == 'none':
            settings['tagline_hidden'] = True
        elif values.get('display') == 'inline':
            settings['tagline_inline'] = True
        pixels(settings, values, 'margin-top', 'tagline_gap')
    elif part == 'brand':
        pixels(settings, values, '--studio-brand-inset', 'padding_inline')
    return settings


def hero_action(style):
    values = declarations(style)
    if values.get('--studio-action') != '1':
        return {}
    settings = {'button_hidden': True} if values.get('display') == 'none' else {}
    if background := color(values.get('background-color', '')):
        settings['button_color'] = background
        if foreground := color(values.get('color', '')):
            settings['button_text_color'] = foreground
    pixels(settings, values, 'min-height', 'button_height')
    pixels(settings, values, 'border-radius', 'button_radius')
    pixels(settings, values, '--studio-button-gap', 'button_gap')
    pixels(settings, values, '--studio-button-width', 'button_width')
    pixels(settings, values, 'font-size', 'button_size')
    if values.get('--studio-button-wide') == '1':
        settings['button_wide'] = True
    return settings


def overline_style(style):
    values = declarations(style)
    settings = {}
    if values.get('display') == 'none':
        settings['overline_hidden'] = True
    if foreground := color(values.get('color', '')):
        settings['overline_color'] = foreground
    pixels(settings, values, 'font-size', 'overline_size')
    pixels(settings, values, 'letter-spacing', 'overline_spacing')
    if values.get('text-align') in {'left', 'center', 'right'}:
        settings['overline_align'] = values['text-align']
    return settings


def split_typography(heading, paragraph, settings):
    """Keep heading overrides separate when a paragraph shares a block."""
    for key, field in [('text_color', 'heading_color'), ('align', 'heading_align'),
                       ('weight', 'heading_weight'), ('line_height', 'heading_line_height'),
                       ('letter_spacing', 'heading_spacing'), ('font', 'heading_font')]:
        if key in heading and key in paragraph and heading[key] != paragraph[key]:
            settings[field] = heading[key]


def text_appearance(style, heading=False):
    result = {}
    values = declarations(style)
    if values.get('display') == 'none':
        result['hidden'] = True
    pixels(result, values, 'font-size', 'heading_size' if heading else 'text_size')
    pixels(result, values, 'letter-spacing', 'letter_spacing')
    if foreground := color(values.get('color', '')):
        result['text_color'] = foreground
    if font := font_family(values.get('font-family', '')):
        result['font'] = font
    if values.get('text-align') in {'left', 'center', 'right'}:
        result['align'] = values['text-align']
    weight = {'normal': '400', 'bold': '700'}.get(values.get('font-weight'), values.get('font-weight'))
    if weight in {'400', '500', '600', '700'}:
        result['weight'] = weight
    elif heading and weight in {'800', '900'}:
        result['heading_weight'] = weight
    line_height = values.get('line-height', '')
    if re.fullmatch(r'(?:\d{1,3}%|\d(?:\.\d{1,2})?)', line_height):
        percent = int(line_height[:-1]) if line_height.endswith('%') else round(float(line_height) * 100)
        if 100 <= percent <= 240:
            result['line_height'] = percent
        elif heading and 85 <= percent < 100:
            result['heading_line_height'] = percent
    return result


def container_appearance(style):
    values = declarations(style)
    mode = values.get('display')
    if mode not in {'flex', 'grid'}:
        return {}
    gap = 12
    if candidate := re.fullmatch(r'(\d{1,2})px|0', values.get('gap', '')):
        gap = min(64, int(candidate[1] or 0))
    align = values.get('align-items', 'stretch')
    align = {'flex-start': 'start', 'flex-end': 'end'}.get(align, align)
    align = align if align in {'start', 'center', 'end', 'stretch'} else 'stretch'
    core = dict(mode=mode, gap=gap, align=align)
    if mode == 'flex':
        direction = values.get('flex-direction', 'row')
        if direction not in {'row', 'column'}:
            return {}
        return {device: dict(core, direction='column' if device == 'mobile' else direction)
                for device in ('mobile', 'tablet', 'desktop')}
    tracks = values.get('grid-template-columns', '1fr')
    unit = r'(?:1fr|minmax\(\s*0(?:px)?\s*,\s*1fr\s*\))'
    if repeat := re.fullmatch(r'repeat\(\s*([1-4])\s*,\s*' + unit + r'\s*\)', tracks):
        columns = int(repeat[1])
    elif re.fullmatch(unit + r'(?:\s+' + unit + '){0,3}', tracks):
        columns = len(re.findall(unit, tracks))
    else:
        return {}
    return {device: dict(core, columns=count) for device, count in
            (('mobile', 1), ('tablet', min(2, columns)), ('desktop', columns))}
