from hashlib import sha256
from io import BytesIO
import json
import os
from uuid import uuid4
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED

from render import asset_path, project_assets
from site_fonts import FONT_FILE, FONT_LIMIT, inspect_font
from storage import clean
from svg_media import LIMIT as SVG_LIMIT, canonical_svg

LIMIT = 45 * 1024 * 1024
MEDIA_LIMIT = 15 * 1024 * 1024

MAX_ARCHIVE_ENTRIES = 3133

def make_backup(project, directory):
    result = BytesIO()
    total = 0
    names = project_assets(project)
    if sum(len(name.split('.')[0]) == 64 for name in names) >= MAX_ARCHIVE_ENTRIES:
        raise ValueError('Слишком много медиафайлов для резервной копии.')
    with ZipFile(result, 'w', ZIP_DEFLATED) as archive:
        archive.writestr('project.json', json.dumps({'format': 1, 'project': clean(project)}, ensure_ascii=False))
        for name in sorted(names):
            path = asset_path(name, directory)
            if not path:
                raise ValueError(f'Файл проекта отсутствует: {name}.')
            if len(name.split('.')[0]) != 64:
                continue
            total += path.stat().st_size
            if total > LIMIT - 2 * 1024 * 1024:
                raise ValueError('Размер медиа превышает предел резервной копии.')
            archive.write(path, 'assets/' + name)
    return result.getvalue()

def read_backup(raw, limit=LIMIT):
    media = {}
    try:
        with ZipFile(BytesIO(raw)) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if len(entries) > MAX_ARCHIVE_ENTRIES or len(names) != len(set(names)) or sum(e.file_size for e in entries) > limit:
                raise ValueError('В архиве слишком много данных или повторяются имена файлов.')
            if 'project.json' not in names or archive.getinfo('project.json').file_size > 2 * 1024 * 1024:
                raise ValueError('В архиве отсутствует корректный project.json.')
            data = json.loads(archive.read('project.json'))
            if not isinstance(data, dict) or data.get('format') != 1:
                raise ValueError('Версия резервной копии не поддерживается.')
            project = clean(data.get('project'))
            assets = project_assets(project)
            custom = {name for name in assets if len(name.split('.')[0]) == 64}
            if set(names) != {'project.json'} | {'assets/' + name for name in custom}:
                raise ValueError('Архив содержит неожиданные файлы или в нём отсутствуют медиа.')
            for name in custom:
                entry = archive.getinfo('assets/' + name)
                font = FONT_FILE.fullmatch(name)
                svg = name.endswith('.svg')
                limit = FONT_LIMIT if font else SVG_LIMIT if svg else MEDIA_LIMIT
                if entry.file_size > limit:
                    raise ValueError('Слишком большой медиафайл.')
                payload = archive.read(entry)
                if svg:
                    if payload != canonical_svg(payload):
                        raise ValueError('В архиве содержится неподготовленный SVG.')
                    suffix = 'svg'
                else:
                    suffix = inspect_font(payload)['extension'] if font else media_type(payload)
                if sha256(payload).hexdigest() + '.' + suffix != name:
                    raise ValueError('Повреждённый или неподдерживаемый медиафайл.')
                media[name] = payload
    except (BadZipFile, UnicodeDecodeError, RuntimeError, NotImplementedError) as exc:
        raise ValueError('Невозможно прочитать ZIP резервной копии.') from exc
    return project, media, sum(entry.file_size for entry in entries)


def restore_backup(raw, store):
    project, media, _ = read_backup(raw)
    for name, payload in media.items():
        write_asset(store.assets, name, payload)
    project['name'] = project['name'][:120] + ' — восстановлен'
    project['base'] = ''
    return store.create(project)

def media_type(raw):
    for prefix, suffix in [(b'\x89PNG\r\n\x1a\n', 'png'), (b'\xff\xd8\xff', 'jpg')]:
        if raw.startswith(prefix):
            return suffix
    if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return 'webp'
    if raw[4:8] == b'ftyp':
        end = int.from_bytes(raw[:4], 'big')
        if 16 <= end <= min(len(raw), 4096) and end % 4 == 0:
            brands = [raw[8:12], *(raw[index:index + 4] for index in range(16, end, 4))]
            if b'avif' in brands or b'avis' in brands:
                return 'avif'
    if raw[4:8] == b'ftyp' and raw[8:12] in {b'isom', b'mp41', b'mp42', b'avc1', b'iso2'}:
        return 'mp4'
    raise ValueError('Поддерживаются PNG, JPEG, WebP, AVIF и MP4 до 15 МБ.')


def prepare_media(raw):
    if raw.removeprefix(b'\xef\xbb\xbf').lstrip().startswith(b'<'):
        return canonical_svg(raw), 'svg'
    return raw, media_type(raw)


def write_asset(directory, name, raw):
    target = directory / name
    if target.is_file():
        return
    temp = directory / uuid4().hex
    try:
        temp.write_bytes(raw)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
