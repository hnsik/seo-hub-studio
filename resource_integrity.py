"""Bounded local checks and explicit, content-addressed repair of project resources."""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from uuid import uuid4

from backup import MEDIA_LIMIT, media_type
from render import ASSET, asset_path, project_assets
from site_fonts import FONT_FILE, FONT_LIMIT, inspect_font
from storage import Conflict
from svg_media import LIMIT as SVG_LIMIT, canonical_svg

BATCH_LIMIT = 256 * 1024 * 1024
PIXEL_LIMIT = 24_000_000
RASTER = {'png': 'PNG', 'jpg': 'JPEG', 'webp': 'WEBP', 'avif': 'AVIF'}


def file_limit(name):
    if FONT_FILE.fullmatch(name):
        return FONT_LIMIT
    if name.endswith('.svg'):
        return SVG_LIMIT
    return MEDIA_LIMIT


def custom_file(name):
    return (isinstance(name, str) and len(name.partition('.')[0]) == 64
            and bool(ASSET.fullmatch(name) or FONT_FILE.fullmatch(name)))


def verify_mp4(payload):
    """Check the local box structure, without a codec, an external process or a URL."""
    remaining = 20000

    def boxes(start, end):
        nonlocal remaining
        while start < end:
            remaining -= 1
            if remaining < 0:
                raise OverflowError('Слишком много секций MP4.')
            if end - start < 8:
                raise ValueError('Оборван заголовок секции MP4.')
            size = int.from_bytes(payload[start:start+4], 'big')
            kind = payload[start+4:start+8]
            header = 8
            if size == 1:
                header = 16
                size = int.from_bytes(payload[start+8:start+16], 'big')
            elif not size:
                size = end - start
            if not header <= size <= end - start:
                raise ValueError('Неверная длина секции MP4.')
            yield kind, start + header, start + size
            start += size

    movie = video = media = False
    for kind, start, end in boxes(0, len(payload)):
        if kind == b'ftyp' and end - start < 8:
            raise ValueError('Оборвана секция типа MP4.')
        if kind == b'mdat' and end > start:
            media = True
        if kind != b'moov':
            continue
        movie = True
        for tag, a, b in boxes(start, end):
            if tag != b'trak':
                continue
            for section, x, y in boxes(a, b):
                if section == b'mdia':
                    for entry, i, j in boxes(x, y):
                        if entry == b'hdlr' and j - i >= 12 and payload[i+8:i+12] == b'vide':
                            video = True
    if not movie or not video or not media:
        raise ValueError('В MP4 не найдены видеодорожка или данные ролика.')


def verify_format(name, payload):
    """Check the declared format independently of the filename digest."""
    extension = name.rsplit('.', 1)[-1]
    if FONT_FILE.fullmatch(name):
        if inspect_font(payload)['extension'] != extension:
            raise ValueError('Расширение шрифта не совпадает с его форматом.')
    elif extension == 'svg':
        if canonical_svg(payload) != payload:
            raise ValueError('SVG не соответствует сохранённому формату Studio.')
    elif media_type(payload) != extension:
        raise ValueError('Расширение файла не совпадает с его форматом.')
    elif extension == 'mp4':
        verify_mp4(payload)
    elif extension in RASTER:
        from PIL import Image
        try:
            with Image.open(BytesIO(payload), formats=[RASTER[extension]]) as image:
                if image.width * image.height > PIXEL_LIMIT:
                    raise OverflowError('Декодирование пропущено для изображения более 24 мегапикселей.')
                image.load()
        except (Image.DecompressionBombError, OSError, SyntaxError, EOFError, KeyError, ValueError) as exc:
            raise ValueError('Не удалось прочитать изображение.') from exc


class ResourceCheck:
    def __init__(self, directory):
        self.directory = directory
        self.checked = {}
        self.remaining = BATCH_LIMIT

    def check(self, name):
        if name not in self.checked:
            try:
                self.checked[name] = self._inspect(name)
            except OSError:
                self.checked[name] = dict(status='unknown', message='Не удалось открыть локальный файл.')
        return self.checked[name]

    def _inspect(self, name):
        if not isinstance(name, str) or not (ASSET.fullmatch(name) or FONT_FILE.fullmatch(name)):
            return dict(status='broken', problem='name', message='Недопустимое имя ресурса.')
        if self.directory.is_symlink():
            return dict(status='unknown', message='Символическая ссылка пропущена.')
        path = asset_path(name, self.directory)
        if (self.directory / name).is_symlink() or path and path.is_symlink():
            return dict(status='unknown', message='Символическая ссылка пропущена.')
        if not path:
            return dict(status='broken', problem='missing', message='Файл отсутствует.', repairable=custom_file(name))
        size = path.stat().st_size
        if size > file_limit(name):
            return dict(status='broken', problem='size', message='Размер превышает лимит Studio.')
        if size > self.remaining:
            return dict(status='unknown', deferred=True,
                        message='Достигнут предел 256 МиБ. Продолжите проверку оставшихся файлов.')
        with path.open('rb') as stream:
            payload = stream.read(size + 1)
        self.remaining -= size
        if len(payload) != size:
            return dict(status='unknown', message='Файл изменился во время проверки.')
        if custom_file(name) and sha256(payload).hexdigest() != path.stem:
            return dict(status='broken', problem='checksum', message='Контрольная сумма SHA-256 не совпадает.',
                        repairable=True)
        try:
            verify_format(name, payload)
        except (ImportError, OverflowError):
            return dict(status='unknown', message='Не удалось подтвердить формат в пределах доступных средств.')
        except ValueError as exc:
            if isinstance(exc.__cause__, ImportError):
                return dict(status='unknown', message=str(exc))
            return dict(status='broken', problem='format', message=str(exc))
        return dict(status='ok')


def restore_original(store, ident, revision, name, confirmed, payload):
    if confirmed is not True or not custom_file(name) or type(revision) is not int:
        raise ValueError('Выберите исходный файл и подтвердите восстановление.')
    if not payload or len(payload) > file_limit(name):
        raise ValueError('Проверьте размер исходного файла.')
    if name.endswith('.svg'):
        payload = canonical_svg(payload)
    if sha256(payload).hexdigest() != name.partition('.')[0]:
        raise ValueError('SHA-256 не совпадает. Выберите исходный файл без изменений.')
    try:
        verify_format(name, payload)
    except (ImportError, OverflowError) as exc:
        raise ValueError('Не удалось проверить исходный файл.') from exc

    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        project = store.get_in_transaction(db, ident)
        if project['revision'] != revision:
            raise Conflict('Проект изменился. Выполните проверку повторно.')
        if name not in project_assets(project):
            raise ValueError('В этой версии проекта нет такого ресурса.')
        target = store.assets / name
        if store.assets.is_symlink() or target.is_symlink() or target.exists() and not target.is_file():
            raise ValueError('Недопустимый путь к ресурсу.')
        if target.is_file():
            with target.open('rb') as stream:
                previous = stream.read(file_limit(name) + 1)
            if len(previous) > file_limit(name):
                raise ValueError('Существующий файл превышает допустимый размер.')
            if previous == payload:
                return dict(restored=False, preserved='')
        else:
            previous = None
        preserved = ''
        staging = store.assets / uuid4().hex
        try:
            with staging.open('xb') as stream:
                stream.write(payload)
            if previous is not None:
                folder = Path(store.root) / 'damaged-assets'
                if folder.is_symlink():
                    raise ValueError('Недопустимый путь для сохранения повреждённого файла.')
                folder.mkdir(exist_ok=True)
                copy = folder / f'{uuid4().hex}-{name}.bak'
                with copy.open('xb') as stream:
                    stream.write(previous)
                preserved = 'damaged-assets/' + copy.name
            os.replace(staging, target)
        finally:
            staging.unlink(missing_ok=True)
        return dict(restored=True, preserved=preserved)
