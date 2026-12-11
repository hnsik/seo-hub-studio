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
    match = re.fullmatch(r'(0|-?\d{1,4}px)', values.get(property_name, ''))
    if match:
        value = int(match[1].removesuffix('px'))
        low, high = NUMERIC[field]
        if low <= value <= high:
            result[field] = value


def box_appearance(style):
    result = {}
    values = declarations(style)
    if background := color(values.get('background-color', '')) or color(values.get('background', '')):
        result['background_color'] = background
    color_pattern = r'(#[\da-f]{3,6}|rgb\([^()]*\))'
    gradient = re.fullmatch(r'linear-gradient\(\s*(\d{1,3})deg\s*,\s*' + color_pattern
                            + r'\s*,\s*' + color_pattern + r'\s*\)',
                            values.get('background-image') or values.get('background', ''))
    if gradient:
        angle, start, end = gradient.groups()
        if int(angle) <= 360 and (start := color(start)) and (end := color(end)):
            result.update(gradient=True, gradient_angle=int(angle), gradient_from=start, gradient_to=end)
    pixels(result, values, 'padding', 'padding')
    pixels(result, values, 'padding', 'padding_inline')
    pixels(result, values, 'padding-block', 'padding')
    pixels(result, values, 'padding-inline', 'padding_inline')
    pixels(result, values, 'border-radius', 'border_radius')
    pixels(result, values, 'max-width', 'max_width')
    return result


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
    line_height = values.get('line-height', '')
    if re.fullmatch(r'(?:\d{1,3}%|\d(?:\.\d{1,2})?)', line_height):
        percent = int(line_height[:-1]) if line_height.endswith('%') else round(float(line_height) * 100)
        if 100 <= percent <= 240:
            result['line_height'] = percent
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
