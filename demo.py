"""Validated settings and markup for an optional external demo."""
from html import escape
import re
from urllib.parse import urlsplit

PUBLIC_HOST = re.compile(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})\Z')
LOCAL_SUFFIXES = {'home', 'internal', 'invalid', 'lan', 'local', 'localhost', 'onion', 'test'}


def clean_demo_url(value):
    if not isinstance(value, str) or len(value) > 2000:
        raise ValueError('Адрес демонстрации должен быть строкой длиной до 2000 символов.')
    value = value.strip()
    if not value:
        return ''
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ''
        valid = (parsed.scheme == 'https' and parsed.username is None and parsed.password is None
                 and parsed.port in (None, 443) and PUBLIC_HOST.fullmatch(host)
                 and host.rsplit('.', 1)[-1] not in LOCAL_SUFFIXES
                 and not any(character.isspace() or ord(character) < 32 or character == '\\' for character in value))
    except ValueError:
        valid = False
    if not valid:
        raise ValueError('Укажите HTTPS-адрес на публичном домене со стандартным портом.')
    return value


def clean_demo(raw):
    if not isinstance(raw, dict) or set(raw) - {'embed', 'source', 'attribution', 'approved'}:
        raise ValueError('Некорректные настройки демонстрации.')
    embed = clean_demo_url(raw.get('embed', ''))
    source = clean_demo_url(raw.get('source', ''))
    attribution = raw.get('attribution', '')
    approved = raw.get('approved', False)
    if not isinstance(attribution, str) or len(attribution) > 300 or type(approved) is not bool:
        raise ValueError('Проверьте подпись источника и подтверждение разрешения.')
    if approved and not (embed and source):
        raise ValueError('Для запуска укажите адрес встраивания и ссылку на источник.')
    return {key: value for key, value in
            (('embed', embed), ('source', source), ('attribution', attribution.strip()), ('approved', approved)) if value}


def demo_enabled(block):
    return block['kind'] == 'demo' and block.get('demo', {}).get('approved') is True


def demo_markup(block, preview, lang):
    settings = block.get('demo', {})
    if not settings:
        return ''
    russian = lang.split('-')[0] == 'ru'
    parts = []
    if demo_enabled(block):
        if preview:
            text = ('Демонстрация запускается на экспортированном сайте.'
                    if russian else 'The demo opens on the exported site.')
            parts.append(f'<p class="demo-preview">{text}</p>')
        else:
            start = 'Запустить демо' if russian else 'Start demo'
            stop = 'Закрыть демо' if russian else 'Close demo'
            title = escape(block['title'] or ('Интерактивная демонстрация' if russian else 'Interactive demo'))
            stage_id = f'demo-{escape(block["id"])}'
            parts.append(f'<button type="button" class="cta demo-start" hidden aria-expanded="false" '
                         f'aria-controls="{stage_id}" data-demo-url="{escape(settings["embed"])}" '
                         f'data-demo-title="{title}" data-demo-stop="{stop}">{start}</button>'
                         f'<div id="{stage_id}" class="demo-stage"></div>')
    if settings.get('source'):
        label = 'Открыть у источника' if russian else 'Open at the source'
        parts.append(f'<p class="demo-source"><a href="{escape(settings["source"])}" target="_blank" '
                     f'rel="noopener noreferrer">{label}</a></p>')
    if settings.get('attribution'):
        parts.append(f'<p class="demo-credit">{escape(settings["attribution"])}</p>')
    return ''.join(parts)
