"""Import selected redistributable static faces from the Google Fonts repository."""
from hashlib import sha256

from importer import fetch_resource
from site_fonts import FONT_LIMIT, LICENSE_LIMIT, inspect_font

REVISION = '5026800714d07231937d92eb4cceabf06e05d74e'
REPOSITORY = 'https://raw.githubusercontent.com/google/fonts'
SOURCE = 'https://github.com/google/fonts/tree'
LICENSE = 'SIL Open Font License 1.1'
FAMILIES = {
    'ptsans': ('PT Sans', '2758cf7a872827f39661cf8cc24188113c030447aefb5ca7145993650076ca8c'),
    'ptserif': ('PT Serif', 'ddf311c28ddf5a5ad9747649837346b67bed9d356789c3072bb27dbce49e514d'),
}
FACES = {(400, 'normal'): 'Regular', (400, 'italic'): 'Italic',
         (700, 'normal'): 'Bold', (700, 'italic'): 'BoldItalic'}


def catalog():
    return dict(families={key: family for key, (family, _) in FAMILIES.items()},
                weights=sorted({weight for weight, _ in FACES}))


def download(family_id, weight, style):
    if (not isinstance(family_id, str) or family_id not in FAMILIES or type(weight) is not int
            or not isinstance(style, str) or (weight, style) not in FACES):
        raise ValueError('Выберите семейство и начертание из каталога Google Fonts.')
    family, license_digest = FAMILIES[family_id]
    folder = f'{REVISION}/ofl/{family_id}'
    font_url = f'{REPOSITORY}/{folder}/{family.replace(" ", "_")}-Web-{FACES[(weight, style)]}.ttf'
    license_url = f'{REPOSITORY}/{folder}/OFL.txt'
    try:
        license_raw, license_final, _ = fetch_resource(license_url, {'text/plain'}, LICENSE_LIMIT, same_origin=True)
        if license_final != license_url or sha256(license_raw).hexdigest() != license_digest:
            raise ValueError('Не удалось подтвердить текст лицензии Google Fonts.')
        raw, font_final, _ = fetch_resource(font_url, {'application/octet-stream', 'font/ttf'}, FONT_LIMIT, same_origin=True)
    except ValueError as exc:
        raise ValueError(f'Ошибка импорта Google Fonts. {exc}') from exc
    info = inspect_font(raw)
    if font_final != font_url or info['extension'] != 'ttf' or info['family'] != family:
        raise ValueError('Загруженный шрифт не соответствует каталогу Google Fonts.')
    return raw, dict(info, file=f'{sha256(raw).hexdigest()}.ttf', license=LICENSE,
                     license_text=license_raw.decode('utf-8-sig'), source=f'{SOURCE}/{folder}',
                     weight=weight, style=style)
