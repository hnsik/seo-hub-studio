"""Page-level static additions and validation shared by storage and rendering."""

FIELDS = ('html', 'css', 'js')
LIMIT = 12000
CONDITIONAL_RULES = {'media', 'supports', 'container', 'layer', 'keyframes', 'starting-style'}
URL_FUNCTIONS = {'url', 'src', 'image', 'image-set', '-webkit-image-set', 'paint', 'attr', 'expression'}


def code_fields(raw):
    if not isinstance(raw, dict) or set(raw) - set(FIELDS):
        raise ValueError('Некорректные настройки кода страницы.')
    fields = {key: raw.get(key, '') for key in FIELDS}
    if any(not isinstance(value, str) or len(value) > LIMIT for value in fields.values()):
        raise ValueError('Максимум 12 000 символов в каждом поле кода.')
    return fields


def css_error(css):
    if not css.strip():
        return ''
    try:
        from tinycss2 import parse_stylesheet
    except ImportError as exc:
        raise ValueError('Для CSS страницы установите зависимости из requirements-code.txt.') from exc
    nodes = parse_stylesheet(css, skip_comments=True, skip_whitespace=True)
    while nodes:
        node = nodes.pop()
        if ((node.type == 'at-rule' and node.lower_at_keyword not in CONDITIONAL_RULES) or
                (node.type == 'at-keyword' and node.lower_value not in CONDITIONAL_RULES)):
            return 'CSS · Используйте обычные правила и локальные медиазапросы без импорта.'
        if node.type == 'url' or node.type == 'function' and node.lower_name in URL_FUNCTIONS:
            return 'CSS · Сетевые ресурсы в коде страницы отключены.'
        if node.type == 'error':
            return 'CSS · Проверьте структуру правил.'
        for key in ('prelude', 'content', 'arguments'):
            nodes.extend(getattr(node, key, None) or [])
    return ''


def clean_page_code(raw):
    fields = code_fields(raw)
    if error := css_error(fields['css']):
        raise ValueError(error)
    return fields if any(fields.values()) else {}
