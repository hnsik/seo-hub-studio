"""Validated per-breakpoint block settings shared by preview, export and audits."""
DEVICES = ('mobile', 'tablet', 'desktop')
QUERIES = {
    'mobile': '(max-width: 599px)',
    'tablet': '(min-width: 600px) and (max-width: 1023px)',
    'desktop': '(min-width: 1024px)',
}
ALIGNMENTS = ('left', 'center', 'right')
CROPS = ('center', 'top', 'bottom', 'left', 'right')
NUMERIC = {
    'padding': (0, 128),
    'text_size': (14, 40),
    'heading_size': (18, 96),
    'button_height': (44, 80),
    'columns': (1, 4),
    'video_width': (25, 100),
}


def clean_layout(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict) or set(raw) - set(DEVICES):
        raise ValueError('Некорректные настройки адаптивности.')
    result = {}
    for device, entry in raw.items():
        if not isinstance(entry, dict) or set(entry) - {*NUMERIC, 'hidden', 'align', 'image', 'crop', 'calm'}:
            raise ValueError('Некорректный параметр адаптивности.')
        settings = {}
        for key, (minimum, maximum) in NUMERIC.items():
            value = entry.get(key)
            if value is None:
                continue
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f'Параметр {key} должен быть целым числом от {minimum} до {maximum}.')
            settings[key] = value
        for key in ('hidden', 'calm'):
            value = entry.get(key, False)
            if type(value) is not bool:
                raise ValueError('Некорректный переключатель адаптивности.')
            if value:
                settings[key] = True
        for key, choices in (('align', ALIGNMENTS), ('crop', CROPS)):
            value = entry.get(key, '')
            if value not in ('', *choices):
                raise ValueError('Некорректное выравнивание или кадрирование.')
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


def styles(blocks):
    output = []
    for device, query in QUERIES.items():
        rules = []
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
            if 'button_height' in settings:
                rules.append(f'{selector} .cta{{min-height:{settings["button_height"]}px}}')
                if device == 'mobile' and block['kind'] == 'mobile_cta' and visible(block, device):
                    rules.append(f'.site.has-mobile-cta:has({selector})'
                                 f'{{--mobile-cta-extra:{settings["button_height"] - 44}px}}')
            if 'columns' in settings:
                rules.append(f'{selector} .cards,{selector}.gallery:not(.carousel) .image-strip'
                             f'{{grid-template-columns:repeat({settings["columns"]},minmax(0,1fr))}}')
            if 'video_width' in settings:
                rules.append(f'{selector} video{{width:{settings["video_width"]}%}}')
            if 'crop' in settings:
                rules.append(f'{selector} img{{object-position:{settings["crop"]}}}')
            if settings.get('calm'):
                rules.append(f'.motion {selector} img,.motion {selector} .cta'
                             '{animation:none;transition:none}')
        if rules:
            output.append(f'@media {query}{{{"".join(rules)}}}')
    return ''.join(output)
