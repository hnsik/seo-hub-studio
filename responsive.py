"""Validated per-breakpoint block settings shared by preview, export and audits."""
DEVICES = ('mobile', 'tablet', 'desktop')
ALIGNMENTS = ('left', 'center', 'right')

def clean_layout(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict) or set(raw) - set(DEVICES):
        raise ValueError('Некорректные настройки адаптивности.')
    result = {}
    for device, entry in raw.items():
        if not isinstance(entry, dict) or set(entry) - {'hidden', 'padding', 'align'}:
            raise ValueError('Некорректный параметр адаптивности.')
        hidden = entry.get('hidden', False)
        padding = entry.get('padding')
        align = entry.get('align', '')
        if type(hidden) is not bool or padding is not None and (type(padding) is not int or not 0 <= padding <= 128):
            raise ValueError('Отступ должен быть целым числом от 0 до 128.')
        if align not in ('', *ALIGNMENTS):
            raise ValueError('Некорректное выравнивание.')
        settings = {}
        if hidden:
            settings['hidden'] = True
        if padding is not None:
            settings['padding'] = padding
        if align:
            settings['align'] = align
        if settings:
            result[device] = settings
    return result

def visible(block, device):
    return not block.get('layout', {}).get(device, {}).get('hidden', False)

def styles(blocks):
    queries = {
        'mobile': '(max-width: 599px)',
        'tablet': '(min-width: 600px) and (max-width: 1023px)',
        'desktop': '(min-width: 1024px)',
    }
    output = []
    for device, query in queries.items():
        rules = []
        for block in blocks:
            settings = block.get('layout', {}).get(device, {})
            if not settings:
                continue
            selector = f'[data-block="{block["id"]}"]'
            if settings.get('hidden'):
                rules.append(f'{selector}{{display:none}}')
            if 'padding' in settings:
                rules.append(f'{selector}:not(.hero),{selector}.hero>.wrap'
                             f'{{padding-block:{settings["padding"]}px}}')
            if 'align' in settings:
                rules.append(f'{selector}{{text-align:{settings["align"]}}}')
        if rules:
            output.append(f'@media {query}{{{"".join(rules)}}}')
    return ''.join(output)
