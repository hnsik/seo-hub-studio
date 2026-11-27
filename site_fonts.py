"""Local project fonts, coverage checks and generated CSS."""
from io import BytesIO
import re
from struct import error as StructError, unpack_from
from threading import BoundedSemaphore
import zlib

FONT_LIMIT = 4 * 1024 * 1024
LICENSE_LIMIT = 16 * 1024
EXPANDED_LIMIT = 16 * 1024 * 1024
FONT_FILE = re.compile(r'[a-f0-9]{64}\.(?:woff2?|ttf|otf)\Z')
FONT_SOURCE = re.compile(r'https://github\.com/google/fonts/tree/[a-f0-9]{40}/ofl/[a-z0-9]+\Z')
TYPES = {b'wOFF': 'woff', b'wOF2': 'woff2', b'\x00\x01\x00\x00': 'ttf', b'OTTO': 'otf'}
MIME = {'.woff': 'font/woff', '.woff2': 'font/woff2', '.ttf': 'font/ttf', '.otf': 'font/otf'}
FORMATS = {'woff': 'woff', 'woff2': 'woff2', 'ttf': 'truetype', 'otf': 'opentype'}
FALLBACKS = {'system': 'system-ui,sans-serif', 'serif': 'Georgia,serif', 'mono': 'ui-monospace,monospace'}
WEIGHTS = tuple(range(100, 1000, 100))
COMPRESSION_WORKER = BoundedSemaphore(1)


def check_compression(raw, extension):
    header = 44 if extension == 'woff' else 48
    if len(raw) < header:
        raise ValueError('Не удалось прочитать заголовок шрифта.')
    length, tables, expanded = unpack_from('>IH2xI', raw, 8)
    if length != len(raw) or not 1 <= tables <= 256 or not 20 <= expanded <= EXPANDED_LIMIT:
        raise ValueError('Некорректный размер сжатого шрифта.')
    if extension == 'woff':
        directory_end = header + 20 * tables
        if directory_end > len(raw):
            raise ValueError('Неполный каталог таблиц шрифта.')
        total = 0
        for index in range(tables):
            offset, packed, size = unpack_from('>III', raw, header + 20 * index + 4)
            total += size
            if not directory_end <= offset <= len(raw) - packed or packed > size or total > EXPANDED_LIMIT:
                raise ValueError('Некорректная таблица шрифта.')
            if packed < size:
                decoder = zlib.decompressobj()
                data = decoder.decompress(raw[offset:offset + packed], size + 1)
                if len(data) != size or not decoder.eof:
                    raise ValueError('Некорректный размер таблицы шрифта.')
        return
    from brotli import Decompressor, error as BrotliError
    from fontTools.ttLib.woff2 import WOFF2DirectoryEntry

    stream = BytesIO(raw)
    stream.seek(header)
    total = 0
    for _ in range(tables):
        entry = WOFF2DirectoryEntry()
        entry.fromFile(stream)
        total += entry.length
        if total > EXPANDED_LIMIT:
            raise ValueError('Размер распакованного шрифта превышает 16 МБ.')
    packed = unpack_from('>I', raw, 20)[0]
    if not 0 < packed <= len(raw) - stream.tell():
        raise ValueError('Некорректный размер таблиц шрифта.')
    decoder = Decompressor()
    try:
        data = decoder.process(stream.read(packed), total + 1)
    except BrotliError as exc:
        raise ValueError('Не удалось распаковать таблицы шрифта.') from exc
    if len(data) != total or not decoder.is_finished():
        raise ValueError('Некорректный размер распакованных таблиц шрифта.')


def inspect_font(raw, sample=''):
    if not isinstance(sample, str) or len(sample) > 480:
        raise ValueError('Введите до 480 символов для проверки шрифта.')
    extension = TYPES.get(raw[:4])
    if not extension or not 20 <= len(raw) <= FONT_LIMIT:
        raise ValueError('Выберите WOFF, WOFF2, TTF или OTF размером до 4 МБ.')
    try:
        from fontTools.ttLib import TTFont, TTLibError
    except ImportError as exc:
        raise ValueError('Для работы со шрифтами установите зависимости из requirements-fonts.txt.') from exc
    try:
        if extension.startswith('woff'):
            check_compression(raw, extension)
        with TTFont(BytesIO(raw), lazy=True) as face:
            cmap = face.getBestCmap()
            if not cmap:
                raise ValueError('В шрифте отсутствует карта Unicode.')
            family = face['name'].getBestFamilyName() if 'name' in face else ''
            supported = set(cmap)
    except (TTLibError, OSError, KeyError, IndexError, OverflowError, StructError, zlib.error, ImportError) as exc:
        raise ValueError('Не удалось прочитать структуру шрифта.') from exc
    requested = [char for char in dict.fromkeys(sample) if char.isprintable() and not char.isspace()]
    missing = [char for char in requested if ord(char) not in supported]
    return dict(extension=extension, family=(family or 'Шрифт')[:140], glyphs=len(supported),
                missing=missing, checked=len(requested))


def compress_woff2(raw):
    if TYPES.get(raw[:4]) not in {'ttf', 'otf'}:
        raise ValueError('Выберите начертание TTF или OTF.')
    if not COMPRESSION_WORKER.acquire(blocking=False):
        raise ValueError('Дождитесь завершения сжатия другого шрифта.')
    try:
        info = inspect_font(raw)
        from fontTools.ttLib import TTFont, TTLibError

        output = BytesIO()
        try:
            with TTFont(BytesIO(raw), lazy=True, recalcBBoxes=False, recalcTimestamp=False) as face:
                face.flavor = 'woff2'
                face.save(output)
        except (TTLibError, OSError, KeyError, IndexError, OverflowError, StructError, ImportError) as exc:
            raise ValueError('Не удалось преобразовать шрифт в WOFF2.') from exc
        compressed = output.getvalue()
        if len(compressed) >= len(raw):
            raise ValueError('Копия WOFF2 не меньше исходного файла.')
        converted = inspect_font(compressed)
        if (converted['extension'], converted['family'], converted['glyphs']) != ('woff2', info['family'], info['glyphs']):
            raise ValueError('Не удалось сохранить начертание при преобразовании в WOFF2.')
        return compressed
    finally:
        COMPRESSION_WORKER.release()


def clean_fonts(raw):
    if not isinstance(raw, dict) or set(raw) - {'fallback', 'faces'}:
        raise ValueError('Некорректные настройки шрифтов.')
    fallback = raw.get('fallback', 'system')
    faces = raw.get('faces', [])
    if not isinstance(fallback, str) or fallback not in FALLBACKS or not isinstance(faces, list) or len(faces) > 18:
        raise ValueError('Проверьте резервный шрифт и список начертаний.')
    entries = []
    seen = set()
    for face in faces:
        if not isinstance(face, dict) or set(face) - {'file', 'family', 'license', 'approved', 'weight', 'style',
                                                    'license_text', 'source'}:
            raise ValueError('Некорректное начертание шрифта.')
        filename, family, license_note = (face.get(key, '') for key in ('file', 'family', 'license'))
        weight, style = face.get('weight'), face.get('style')
        if not isinstance(filename, str) or not FONT_FILE.fullmatch(filename):
            raise ValueError('Укажите локальный файл шрифта.')
        if not isinstance(family, str) or len(family) > 140 or not isinstance(license_note, str) or not 1 <= len(license_note.strip()) <= 500:
            raise ValueError('Укажите сведения о лицензии шрифта.')
        if face.get('approved') is not True:
            raise ValueError('Подтвердите право распространять шрифт на сайте.')
        if type(weight) is not int or weight not in WEIGHTS or style not in ('normal', 'italic') or (weight, style) in seen:
            raise ValueError('Для каждого веса и стиля можно выбрать один файл.')
        seen.add((weight, style))
        entry = dict(file=filename, family=family.strip(), license=license_note.strip(),
                     approved=True, weight=weight, style=style)
        if 'source' in face or 'license_text' in face:
            source, license_text = face.get('source'), face.get('license_text')
            if (not isinstance(source, str) or not FONT_SOURCE.fullmatch(source) or
                    not isinstance(license_text, str) or not license_text.strip() or '\x00' in license_text):
                raise ValueError('Проверьте источник и полный текст лицензии шрифта.')
            try:
                license_size = len(license_text.encode())
            except UnicodeError as exc:
                raise ValueError('Текст лицензии должен быть в UTF-8.') from exc
            if license_size > LICENSE_LIMIT:
                raise ValueError('Текст лицензии шрифта превышает 16 КБ.')
            entry.update(source=source, license_text=license_text)
        entries.append(entry)
    return dict(fallback=fallback, faces=entries) if entries else {}


def font_names(project):
    return {face['file'] for face in project.get('custom_fonts', {}).get('faces', [])}


def font_notices(settings):
    notices = dict.fromkeys((face['family'], face['source'], face['license_text'])
                           for face in settings.get('faces', []) if 'license_text' in face)
    return '\n\n'.join(f'{family}\n{source}\n\n{license_text.rstrip()}\n'
                       for family, source, license_text in notices).encode()


def font_styles(settings, prefix, directory, find_asset, assets):
    rules = []
    for face in settings.get('faces', []):
        path = find_asset(face['file'], directory)
        if path is None:
            continue
        assets.add(path)
        extension = path.suffix[1:]
        rules.append('@font-face{font-family:"Studio Custom";'
                     f'src:url("{prefix}{path.name}") format("{FORMATS[extension]}");'
                     f'font-weight:{face["weight"]};font-style:{face["style"]};font-display:swap}}')
    if rules:
        rules.append(f':root{{--site-font:"Studio Custom",{FALLBACKS[settings["fallback"]]}}}')
    return ''.join(rules)
