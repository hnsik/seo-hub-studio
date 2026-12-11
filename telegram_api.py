"""Telegram Bot API transport with bounded responses and sanitized outcomes."""
from http.client import HTTPConnection, HTTPSConnection, HTTPException
import json
import re

TOKEN = re.compile(r'[1-9][0-9]{0,19}:[A-Za-z0-9_-]{20,128}')
CHAT = re.compile(r'-?[1-9][0-9]{0,18}')


def bot_token(value):
    if not isinstance(value, str) or not TOKEN.fullmatch(value):
        raise ValueError('Укажите токен бота Telegram.')
    return value


def chat_id(value):
    if not isinstance(value, str) or not CHAT.fullmatch(value) or not -(2**63) <= int(value) < 2**63:
        raise ValueError('Укажите числовой ID чата Telegram.')
    return value


def send_message(token, chat, text):
    # Use the fixed API host and avoid redirect handlers or environment proxies.
    token, chat = bot_token(token), chat_id(chat)
    connection: HTTPConnection = HTTPSConnection('api.telegram.org', timeout=8)
    data = json.dumps({'chat_id': int(chat), 'text': text, 'link_preview_options': {'is_disabled': True}}).encode()
    try:
        connection.request('POST', f'/bot{token}/sendMessage', data, {'Content-Type': 'application/json'})
        response = connection.getresponse()
        if response.status == 429:
            try:
                body = json.loads(response.read(8193))
                parameters = body.get('parameters') if isinstance(body, dict) else None
                delay = parameters.get('retry_after') if isinstance(parameters, dict) else None
            except (ValueError, UnicodeError):
                delay = None
            return 'retry', min(max(delay, 5), 86400) if type(delay) is int else 60
        if response.status in (400, 401, 403, 404):
            return 'rejected', 0
        if response.status != 200:
            return 'unknown', 0
        payload = response.read(8193)
        if len(payload) > 8192:
            return 'unknown', 0
        body = json.loads(payload)
        result = body.get('result') if isinstance(body, dict) else None
        if isinstance(result, dict) and body.get('ok') is True and type(result.get('message_id')) is int:
            target = result.get('chat')
            if isinstance(target, dict) and type(target.get('id')) is int and target['id'] == int(chat):
                return 'sent', 0
        return 'unknown', 0
    except (OSError, HTTPException, ValueError):
        return 'unknown', 0
    finally:
        connection.close()
