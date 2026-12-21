"""Read published GitHub assets without forwarding credentials to the asset CDN."""
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
from time import monotonic
from urllib.parse import urlsplit

import github_api
import release_manifest as manifest

API = '/repos/' + manifest.REPOSITORY
CDN_HOSTS = {'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}
NETWORK_ERRORS = (OSError, HTTPException)
TRANSFER_TIMEOUT = 240


class Unavailable(ValueError):
    pass


def asset_id(value):
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise ValueError('GitHub вернул некорректный идентификатор файла обновления.')
    return value


def latest(token):
    # The stable GitHub endpoint excludes drafts and prereleases.
    try:
        return github_api.request(API + '/releases/latest', token, limit=256 * 1024)
    except github_api.Rejected as exc:
        if exc.status != 404:
            raise Unavailable('Не удалось проверить доступ к каналу обновлений GitHub.') from exc
        repository = github_api.request(API, token, limit=256 * 1024)
        name = repository.get('full_name') if isinstance(repository, dict) else None
        if not isinstance(name, str) or name.lower() != manifest.REPOSITORY:
            raise Unavailable('GitHub не подтвердил репозиторий обновлений.') from exc
        return None


def tag_commit(tag, token):
    result = github_api.request(f'{API}/commits/{tag}', token)
    return github_api.oid(result.get('sha') if isinstance(result, dict) else None)


def cdn_location(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 8192 or any(ord(char) <= 32 for char in value):
        raise ValueError('GitHub вернул недопустимый адрес скачивания.')
    parts = urlsplit(value)
    if (parts.scheme != 'https' or parts.netloc not in CDN_HOSTS or not parts.path.startswith('/')
            or parts.path.startswith('//') or parts.fragment):
        raise ValueError('GitHub перенаправил файл за пределы канала обновлений.')
    return parts.netloc, parts.path + ('?' + parts.query if parts.query else '')


@contextmanager
def asset(ident, token):
    head = {'Authorization': 'Bearer ' + token, 'Accept': 'application/octet-stream', 'User-Agent': 'SEOHubStudio',
            'X-GitHub-Api-Version': '2022-11-28'}
    connection = HTTPSConnection('api.github.com', timeout=15)
    cdn = None
    try:
        connection.request('GET', f'{API}/releases/assets/{asset_id(ident)}', headers=head)
        response = connection.getresponse()
        if response.status in (301, 302, 303, 307, 308):
            host, path = cdn_location(response.getheader('Location'))
            cdn = HTTPSConnection(host, timeout=15)
            cdn.request('GET', path, headers={'User-Agent': 'SEOHubStudio', 'Accept': 'application/octet-stream'})
            response = cdn.getresponse()
        if response.status != 200:
            raise Unavailable('GitHub не выдал файл проверенного выпуска.')
        yield response
    except NETWORK_ERRORS as exc:
        raise Unavailable('Связь с каналом обновлений прервалась.') from exc
    finally:
        if cdn:
            cdn.close()
        connection.close()


def read_manifest(ident, token, size):
    with asset(ident, token) as response:
        body = response.read(size + 1)
    if len(body) != size:
        raise ValueError('Размер манифеста не совпал с опубликованным файлом.')
    return body


def stream_installer(ident, token, expected, sink):
    received = 0
    digest = sha256()
    deadline = monotonic() + TRANSFER_TIMEOUT
    with asset(ident, token) as response:
        content_length = response.getheader('Content-Length')
        if content_length is not None and content_length != str(expected['bytes']):
            raise ValueError('Размер ответа не совпал с подписанным манифестом.')
        while True:
            if monotonic() >= deadline:
                raise Unavailable('Истёк срок скачивания установщика.')
            block = response.read1(min(manifest.CHUNK, expected['bytes'] - received + 1))
            if not block:
                break
            received += len(block)
            if received > expected['bytes']:
                raise ValueError('Файл установщика превышает подписанный размер.')
            digest.update(block)
            sink.write(block)
    if (received, digest.hexdigest()) != (expected['bytes'], expected['sha256']):
        raise ValueError('Размер или SHA-256 установщика не совпал с подписанным манифестом.')
