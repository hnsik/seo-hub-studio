"""Check the four downloaded Studio artifacts against an independent Git commit and installer hash."""
from argparse import ArgumentParser
from hashlib import file_digest
from io import BytesIO
from pathlib import Path, PurePosixPath
import re
import struct
import subprocess
from zipfile import ZipFile


SETUP = 'SEOHubStudio-Setup-x64.exe'
PORTABLE = 'SEOHubStudio-Portable-x64.zip'
SOURCES = 'SEOHubStudio-Source.zip'
GUIDE = 'SEOHubStudio-Guide-RU.pdf'
FILES = (SETUP, SOURCES, PORTABLE, GUIDE)
ROOT = Path(__file__).resolve().parents[1]
PREFIX = 'SEOHubStudio/'


def require(ok, context):
    if not ok:
        raise ValueError(f'Проверка не пройдена. {context}')


def entries(archive):
    names = set()
    files = {}
    for row in archive.infolist():
        path = row.filename
        parts = PurePosixPath(path).parts
        require(path.startswith(PREFIX) and '..' not in parts and '\\' not in path and ':' not in path
                and str(PurePosixPath(path)) == path.rstrip('/'), 'Некорректный путь в ZIP')
        require(path.casefold() not in names, 'Повторяющееся имя в ZIP')
        names.add(path.casefold())
        if not row.is_dir():
            files[path[len(PREFIX):]] = row
    require(archive.testzip() is None, 'Контрольная сумма записи ZIP')
    return files


def verify_sources(source, revision):
    require(re.fullmatch(r'[0-9a-f]{40}', revision), 'Нужен полный идентификатор коммита')
    committed = subprocess.check_output(['git', 'archive', '--format=zip', revision], cwd=ROOT)
    with ZipFile(source) as archive, ZipFile(BytesIO(committed)) as baseline:
        actual = entries(archive)
        expected = {r.filename for r in baseline.infolist() if not r.is_dir()}
        require(set(actual) == expected, 'Перечень файлов исходного кода отличается от Git')
        web = {}
        for name in sorted(expected):
            body = archive.read(actual[name])
            require(body == baseline.read(name), f'Отличается файл {name}')
            if name.startswith('web/') or name == 'experiment_runtime.py':
                web[name] = body
        print(f'Сверены {len(actual)} файлов исходного кода с {revision}.')
        return web


def verify_x64(stream):
    header = stream.read(64)
    require(len(header) == 64 and header.startswith(b'MZ'), 'Заголовок программы Windows')
    start = struct.unpack_from('<I', header, 60)[0]
    require(64 <= start <= 1024 * 1024, 'Положение заголовка PE')
    stream.read(start - 64)
    require(stream.read(6) == b'PE\0\0\x64\x86', 'Ожидается исполняемый файл AMD64')


def verify_portable(package, web):
    with ZipFile(package) as archive:
        items = entries(archive)
        for name in ('SEOHubStudio.exe', 'SEOHubStudio-MCP.exe'):
            require(name in items, f'Нет {name}')
            with archive.open(items[name]) as stream:
                verify_x64(stream)
        for name in items:
            lower = name.casefold()
            require(not lower.endswith(('.sqlite3', '.sqlite3-wal', '.sqlite3-shm')) and
                    not lower.startswith(('profile/', 'unins')), 'Лишние файлы в Portable')
        require('Start-Portable.cmd' in items, 'Нет команды запуска')
        launcher = archive.read(items['Start-Portable.cmd'])
        require(b'SEOHubStudio.exe' in launcher and b'--data "%~dp0Profile"' in launcher, 'Профиль Portable')
        packaged = {n[len('_internal/'):] for n in items if n.startswith('_internal/web/')}
        require(packaged == {n for n in web if n.startswith('web/')}, 'Состав папки web')
        for name, data in web.items():
            key = '_internal/' + name
            require(key in items, f'В Portable отсутствует {name}')
            body = archive.read(items[key])
            if body != data and Path(name).suffix in ('.css', '.html', '.js', '.py', '.svg', '.txt', '.json'):
                body, data = (value.replace(b'\r\n', b'\n') for value in (body, data))
            require(body == data, f'Отличается ресурс Portable {name}')
        print(f'Обе программы x64 проверены. Сверено ресурсов · {len(web)}. В Portable файлов · {len(items)}.')


def check(load, revision, expected):
    web = {}
    require(re.fullmatch(r'[0-9a-fA-F]{64}', expected), 'Укажите проверенный SHA-256 установщика')
    for name in FILES:
        digest, filename = load(name + '.sha256').decode('utf-8-sig').strip().split()
        require(filename.lstrip('*') == name, 'Имя файла в SHA-256')
        with load(name, stream=True) as handle:
            actual = file_digest(handle, 'sha256').hexdigest()
            require(actual == digest.lower(), f'SHA-256 {name}')
            handle.seek(0)
            if name == SETUP:
                require(actual == expected.lower() and handle.read(2) == b'MZ', 'Установщик')
            elif name == GUIDE:
                require(handle.read(5) == b'%PDF-', 'Формат руководства')
            elif name == SOURCES:
                web = verify_sources(handle, revision)
            elif name == PORTABLE:
                verify_portable(handle, web)
        print(name, actual)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('revision')
    parser.add_argument('installer_sha256')
    options = parser.parse_args()

    def load(name, stream=False):
        path = options.directory / name
        require(path.is_file(), f'Нет файла {name}')
        return path.open('rb') if stream else path.read_bytes()

    check(load, options.revision, options.installer_sha256)


if __name__ == '__main__':
    main()
