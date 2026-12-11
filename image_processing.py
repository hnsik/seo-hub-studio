"""Bounded, local conversion of still raster images into new media assets."""
from base64 import b64encode
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from threading import BoundedSemaphore

from backup import MEDIA_LIMIT
from render import ASSET, asset_path

FORMATS = {'webp': 'WEBP', 'avif': 'AVIF', 'jpg': 'JPEG', 'png': 'PNG'}
RATIOS = {'original': None, 'square': (1, 1), 'landscape': (16, 9), 'portrait': (4, 5)}
ANCHORS = {'center': (0.5, 0.5), 'top': (0.5, 0), 'bottom': (0.5, 1), 'left': (0, 0.5), 'right': (1, 0.5)}
BATCH_LIMIT = 8
MAX_SOURCE_PIXELS = 24_000_000
MAX_OUTPUT_BYTES = 32 * 1024 * 1024
WORKER = BoundedSemaphore(1)
THUMBNAIL_WORKER = BoundedSemaphore(1)


def catalog():
    return dict(formats={suffix: name for suffix, name in FORMATS.items()}, batchLimit=BATCH_LIMIT)


def is_raster(name):
    return isinstance(name, str) and ASSET.fullmatch(name) and name.rsplit('.', 1)[-1] in FORMATS


def read_source(path):
    with path.open('rb') as stream:
        raw = stream.read(MEDIA_LIMIT + 1)
    if len(raw) > MEDIA_LIMIT:
        raise ValueError('Исходное изображение превышает 15 МБ.')
    return raw


def raster_path(name, directory):
    if not is_raster(name):
        raise ValueError('Выберите локальное изображение PNG, JPEG, WebP или AVIF.')
    path = asset_path(name, directory)
    if path is None:
        raise ValueError(f'Файл отсутствует: {name}.')
    return path


def settings(data):
    files = data.get('files')
    extension, ratio, anchor = (data.get(name) for name in ('format', 'ratio', 'anchor'))
    long_edge, quality = data.get('long_edge'), data.get('quality')
    if (not isinstance(files, list) or not 1 <= len(files) <= BATCH_LIMIT or
            not all(map(is_raster, files)) or len(set(files)) != len(files)):
        raise ValueError(f'Выберите от 1 до {BATCH_LIMIT} разных растровых изображений.')
    if (not all(isinstance(value, str) for value in (extension, ratio, anchor)) or
            extension not in FORMATS or ratio not in RATIOS or anchor not in ANCHORS or
            type(long_edge) is not int or not 1 <= long_edge <= 4096 or
            type(quality) is not int or not 1 <= quality <= 100):
        raise ValueError('Укажите формат, обрезку, размер до 4096 px и качество от 1 до 100.')
    return files, extension, RATIOS[ratio], ANCHORS[anchor], long_edge, quality


def crop_box(size, ratio, anchor):
    width, height = size
    if ratio is None:
        return 0, 0, width, height
    horizontal, vertical = ratio
    crop_width = max(1, min(width, round(height * horizontal / vertical)))
    crop_height = max(1, min(height, round(width * vertical / horizontal)))
    left = round((width - crop_width) * anchor[0])
    top = round((height - crop_height) * anchor[1])
    return left, top, left + crop_width, top + crop_height


def check_still(source):
    if source.width * source.height > MAX_SOURCE_PIXELS:
        raise ValueError('Изображение превышает 24 мегапикселя.')
    if getattr(source, 'is_animated', False):
        raise ValueError('Выберите статическое изображение.')


def inspect_still(raw, extension):
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError('Для обработки изображений установите зависимости из requirements-media.txt.') from exc
    try:
        with Image.open(BytesIO(raw), formats=[FORMATS[extension]]) as source:
            check_still(source)
            source.load()
            return source.size
    except (Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise ValueError('Провайдер вернул повреждённое изображение.') from exc


def convert(raw, extension, ratio, anchor, long_edge, quality):
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ValueError('Для обработки изображений установите зависимости из requirements-media.txt.') from exc
    try:
        with Image.open(BytesIO(raw), formats=list(FORMATS.values())) as source:
            check_still(source)
            ImageOps.exif_transpose(source, in_place=True)
            with source.crop(crop_box(source.size, ratio, anchor)) as cropped, cropped.convert('RGBA') as picture:
                picture.info.clear()
                picture.thumbnail((long_edge, long_edge), Image.Resampling.LANCZOS)
                output = BytesIO()
                if extension == 'jpg':
                    with Image.new('RGB', picture.size, 'white') as opaque:
                        opaque.paste(picture, mask=picture.getchannel('A'))
                        opaque.save(output, 'JPEG', quality=quality, optimize=True)
                elif extension == 'png':
                    picture.save(output, 'PNG', optimize=True)
                elif extension == 'avif':
                    picture.save(output, 'AVIF', quality=quality, max_threads=2, speed=8)
                else:
                    picture.save(output, 'WEBP', quality=quality, method=4)
                return output.getvalue(), picture.size
    except (Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise ValueError('Не удалось обработать растровое изображение.') from exc


def prepare(data, directory):
    names, extension, ratio, anchor, long_edge, quality = settings(data)
    if not WORKER.acquire(blocking=False):
        raise ValueError('Обработка уже выполняется. Повторите после её завершения.')
    try:
        total = 0
        prepared = []
        for name in names:
            raw = read_source(raster_path(name, directory))
            try:
                payload, (width, height) = convert(raw, extension, ratio, anchor, long_edge, quality)
            except ValueError as exc:
                raise ValueError(f'{name}. {exc}') from exc
            total += len(payload)
            if len(payload) > MEDIA_LIMIT or total > MAX_OUTPUT_BYTES:
                raise ValueError('Копии превышают доступный объём. Уменьшите размер или число изображений.')
            filename = f'{sha256(payload).hexdigest()}.{extension}'
            prepared.append((dict(original=name, filename=filename, original_size=len(raw), width=width,
                                  height=height, size=len(payload)), payload))
        return prepared
    finally:
        WORKER.release()


@lru_cache(maxsize=96)
def cached_thumbnail(path, modified, size):
    return convert(read_source(path), 'webp', None, ANCHORS['center'], 320, 72)[0]


def thumbnail(name, directory):
    path = raster_path(name, directory)
    with THUMBNAIL_WORKER:
        info = path.stat()
        return cached_thumbnail(path, info.st_mtime_ns, info.st_size)


def code_preview_images(paths, directory):
    images = {}
    remaining = 800 * 1024
    for path in sorted(paths):
        if len(images) >= 16 or not remaining:
            break
        if not is_raster(path.name):
            continue
        try:
            raw = thumbnail(path.name, directory)
        except (OSError, ValueError):
            continue
        encoded = b64encode(raw).decode('ascii')
        if len(encoded) <= remaining:
            images['/assets/' + path.name] = 'data:image/webp;base64,' + encoded
            remaining -= len(encoded)
    return images


def vision_image(name, directory):
    raw = read_source(raster_path(name, directory))
    return convert(raw, 'jpg', None, ANCHORS['center'], 768, 82)[0]
