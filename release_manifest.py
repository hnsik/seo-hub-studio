"""Signed metadata shared by the update checker and the offline release tool."""
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from hashlib import sha256
import json
from pathlib import Path
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

APP_VERSION = '0.1.1'
REPOSITORY = 'hnsik/seo-hub-studio'
INSTALLER = 'SEOHubStudio-Setup-x64.exe'
MANIFEST = 'SEOHubStudio-update.json'
MANIFEST_LIMIT = 32_768
INSTALLER_LIMIT = 600 * 1024 * 1024
CHUNK = 256 * 1024
VERSION = re.compile(r'(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})')
DIGEST = re.compile(r'[0-9a-f]{64}')
COMMIT = re.compile(r'[0-9a-f]{40}')
FIELDS = {'format', 'repository', 'version', 'platform', 'installer', 'bytes', 'sha256', 'source', 'changes'}


def version(value):
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise ValueError('Недопустимый номер версии выпуска.')
    return tuple(map(int, value.split('.')))


def trusted_key():
    path = Path(__file__).resolve().with_name('release-trust.pub')
    try:
        with path.open('rb') as file:
            value = file.read(80).decode('ascii').strip().lower()
    except (OSError, UnicodeError):
        return None
    return bytes.fromhex(value) if DIGEST.fullmatch(value) else None


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Манифест содержит повторяющиеся поля.')
    return result


def read_json(payload):
    try:
        return json.loads(payload, object_pairs_hook=unique_fields)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ValueError('Нераспознанный формат манифеста обновления.') from exc


def validate(manifest):
    if (not isinstance(manifest, dict) or set(manifest) != FIELDS or type(manifest['format']) is not int
            or manifest['format'] != 1 or manifest['repository'] != REPOSITORY
            or manifest['platform'] != 'windows-x64' or manifest['installer'] != INSTALLER):
        raise ValueError('Манифест выпущен для другого продукта или платформы.')
    version(manifest['version'])
    changes = manifest['changes']
    if (type(manifest['bytes']) is not int or not 1 <= manifest['bytes'] <= INSTALLER_LIMIT
            or not isinstance(manifest['sha256'], str) or not DIGEST.fullmatch(manifest['sha256'])
            or not isinstance(manifest['source'], str) or not COMMIT.fullmatch(manifest['source'])
            or not isinstance(changes, list) or not 1 <= len(changes) <= 30
            or any(not isinstance(line, str) or not 1 <= len(line) <= 320 or not line.strip()
                   or any(ord(char) < 32 or ord(char) == 127 for char in line) for line in changes)):
        raise ValueError('Манифест содержит недопустимые сведения о сборке.')
    return manifest


def verify(envelope, key):
    if not isinstance(key, bytes) or len(key) != 32:
        raise ValueError('В этой сборке отсутствует открытый ключ канала обновления.')
    if not isinstance(envelope, bytes) or not 1 <= len(envelope) <= MANIFEST_LIMIT:
        raise ValueError('Некорректный размер манифеста обновления.')
    payload = read_json(envelope)
    if not isinstance(payload, dict) or set(payload) != {'payload', 'signature'}:
        raise ValueError('Нераспознанный формат подписанного выпуска.')
    try:
        content = b64decode(payload['payload'], validate=True)
        signature = b64decode(payload['signature'], validate=True)
    except (TypeError, ValueError, Base64Error) as exc:
        raise ValueError('Манифест обновления не содержит корректную подпись.') from exc
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(signature, content)
    except InvalidSignature as exc:
        raise ValueError('Подпись манифеста обновления не совпала с ключом выпуска.') from exc
    return validate(read_json(content)), sha256(content).hexdigest()


def make_envelope(manifest, signing_key):
    content = json.dumps(validate(manifest), ensure_ascii=False, sort_keys=True,
                         separators=(',', ':')).encode('utf-8')
    result = json.dumps(dict(payload=b64encode(content).decode(), signature=b64encode(signing_key.sign(content)).decode()),
                        separators=(',', ':')).encode()
    if len(result) > MANIFEST_LIMIT:
        raise ValueError('Сократите список изменений выпуска.')
    return result


def fingerprint(path, limit=INSTALLER_LIMIT):
    digest = sha256()
    length = 0
    with path.open('rb') as file:
        while block := file.read(CHUNK):
            length += len(block)
            if length > limit:
                raise ValueError('Размер файла превышает допустимый предел обновления.')
            digest.update(block)
    return length, digest.hexdigest()
