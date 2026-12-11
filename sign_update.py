"""Create a signed update asset from a tested x64 installer using an offline key."""
from argparse import ArgumentParser
from getpass import getpass
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

import release_manifest as manifest


def sign(installer, key_path, source, changes, output, password=None):
    if installer.name != manifest.INSTALLER:
        raise ValueError('Выберите проверенный установщик ' + manifest.INSTALLER + '.')
    with installer.open('rb') as binary:
        if binary.read(2) != b'MZ':
            raise ValueError('Ожидается установщик Windows.')
    with key_path.open('rb') as key_file:
        key = load_pem_private_key(key_file.read(16_385), password)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError('Нужен закрытый ключ Ed25519 в PEM.')
    size, digest = manifest.fingerprint(installer)
    metadata = dict(format=1, repository=manifest.REPOSITORY, version=manifest.APP_VERSION,
                    platform='windows-x64', installer=manifest.INSTALLER, bytes=size,
                    sha256=digest, source=source, changes=changes)
    envelope = manifest.make_envelope(metadata, key)
    with output.open('xb') as file:
        file.write(envelope)
    return key.public_key().public_bytes_raw().hex()


def main():
    parser = ArgumentParser(description='Создание подписанного манифеста проверенного выпуска Studio.')
    parser.add_argument('--installer', type=Path, required=True)
    parser.add_argument('--key', type=Path, required=True)
    parser.add_argument('--encrypted-key', action='store_true')
    parser.add_argument('--source', required=True, help='SHA коммита проверенной сборки')
    parser.add_argument('--changes', type=Path, required=True, help='UTF-8, одно изменение в строке')
    options = parser.parse_args()
    try:
        with options.changes.open('rb') as file:
            changes = [line.strip() for line in file.read(32_769).decode('utf-8').splitlines() if line.strip()]
        password = getpass('Пароль закрытого ключа: ').encode() if options.encrypted_key else None
        output = options.installer.with_name(manifest.MANIFEST)
        key = sign(options.installer, options.key, options.source, changes, output, password)
    except (OSError, ValueError, TypeError) as exc:
        parser.exit(1, f'Манифест не создан. {exc}\n')
    print(f'{output}\nEd25519 public key: {key}')


if __name__ == '__main__':
    main()
