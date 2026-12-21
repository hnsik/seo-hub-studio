"""Pinned SSH connections and SFTP-only filesystem operations."""
from base64 import b64encode
from contextlib import contextmanager
from hashlib import sha256
from hmac import compare_digest
from io import StringIO
import re
import socket
from time import monotonic

FINGERPRINT = re.compile(r'SHA256:[A-Za-z0-9+/]{43}')


def credentials(raw):
    password = raw.get('password', '')
    key = raw.get('private_key', '')
    if (not isinstance(password, str) or len(password) > 1024 or not isinstance(key, str)
            or len(key) > 64_000 or (key and not key.isascii()) or not (password or key.strip())):
        raise ValueError('Введите пароль SFTP или приватный ключ SSH.')
    return password, key.strip()


def fingerprint(key):
    digest = b64encode(sha256(key.asbytes()).digest()).decode('ascii').rstrip('=')
    return 'SHA256:' + digest


def load_key(library, value, password):
    for kind in (library.Ed25519Key, library.ECDSAKey, library.RSAKey):
        try:
            return kind.from_private_key(StringIO(value), password=password or None)
        except (ValueError, library.SSHException, OSError):
            continue
    raise ValueError('Приватный ключ SSH не прочитан. Проверьте формат и пароль ключа.')


class Channel:
    def __init__(self, sftp, ssh_error):
        self.sftp = sftp
        self.ssh_error = ssh_error
        self.deadline = monotonic() + 210

    def checkpoint(self):
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError('Истёк срок операции SFTP.')
        self.sftp.get_channel().settimeout(min(12, remaining))

    def __getattr__(self, name):
        method = getattr(self.sftp, name)

        def call(*args, **kwargs):
            self.checkpoint()
            try:
                return method(*args, **kwargs)
            except self.ssh_error as exc:
                raise ValueError('Сервер SSH прервал операцию.') from exc

        return call


@contextmanager
def connect(target, authentication):
    try:
        import paramiko
    except ImportError as exc:
        raise ValueError('Установите зависимость SFTP из requirements-code.txt.') from exc
    password, private_key = authentication
    key = load_key(paramiko, private_key, password) if private_key else None
    try:
        with socket.create_connection((target['host'], target['port']), timeout=8) as listener:
            with paramiko.Transport(listener) as transport:
                transport.auth_timeout = 12
                transport.banner_timeout = 12
                transport.channel_timeout = 12
                transport.start_client(timeout=12)
                if not compare_digest(fingerprint(transport.get_remote_server_key()), target['fingerprint']):
                    raise ValueError('Отпечаток ключа сервера SSH отличается. Авторизация не выполнялась.')
                if key is not None:
                    transport.auth_publickey(target['user'], key)
                else:
                    transport.auth_password(target['user'], password, fallback=False)
                if not transport.is_authenticated():
                    raise ValueError('Сервер требует дополнительный способ входа.')
                with paramiko.SFTPClient.from_transport(transport) as sftp:
                    yield Channel(sftp, paramiko.SSHException)
    except paramiko.AuthenticationException as exc:
        raise ValueError('Сервер SFTP отклонил авторизацию.') from exc
    except paramiko.SSHException as exc:
        raise ValueError('Не удалось завершить операцию SSH или получить подтверждение сервера.') from exc
