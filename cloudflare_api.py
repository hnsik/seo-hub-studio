"""Shared HTTPS transport for the Cloudflare v4 API."""
from http.client import HTTPSConnection, HTTPException
import json
import re


class Rejected(ValueError):
    """Cloudflare explicitly rejected the request."""


def token_from(raw, permission):
    value = raw.get('token', '')
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{8,2048}', value):
        raise ValueError(f'Введите API Token Cloudflare с правом {permission}.')
    return value


def request(method, path, token, body=None, content_type='application/json', *,
            scope='проект', missing='Проект или деплой Cloudflare не найден.',
            uncertain='Соединение прервано. Проверьте историю деплоев Cloudflare перед повтором.'):
    connector = HTTPSConnection('api.cloudflare.com', timeout=25)
    if body is not None and not isinstance(body, bytes):
        body = json.dumps(body).encode()
    try:
        connector.request(method, '/client/v4' + path, body, {
            'Authorization': 'Bearer ' + token, 'Content-Type': content_type,
            'Accept': 'application/json', 'User-Agent': 'SEOHubStudio',
        })
        response = connector.getresponse()
        if response.status in {401, 403}:
            raise Rejected(f'Cloudflare отклонил токен или права на {scope}.')
        if response.status == 404:
            raise Rejected(missing)
        if response.status == 429:
            raise Rejected('Cloudflare ограничил частоту запросов.')
        if not 200 <= response.status < 300:
            error = Rejected if 400 <= response.status < 500 and response.status != 408 else ValueError
            raise error(f'Cloudflare вернул HTTP {response.status}.')
        data = response.read(1_048_577)
        if len(data) > 1_048_576:
            raise ValueError('Слишком большой ответ Cloudflare.')
        try:
            decoded = json.loads(data)
        except ValueError as exc:
            raise ValueError('Cloudflare вернул ответ неожиданного формата.') from exc
        if not isinstance(decoded, dict):
            raise ValueError('Cloudflare вернул ответ неожиданного формата.')
        if decoded.get('success') is False:
            raise Rejected(f'Cloudflare отклонил операцию. Проверьте {scope}, права и лимиты.')
        if decoded.get('success') is not True:
            raise ValueError('Cloudflare вернул ответ неожиданного формата.')
        return decoded.get('result')
    except (OSError, HTTPException) as exc:
        raise ValueError(uncertain) from exc
    finally:
        connector.close()
