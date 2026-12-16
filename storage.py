from contextlib import contextmanager, closing
from datetime import datetime, UTC
from pathlib import Path
import json
import re
import sqlite3
from uuid import uuid4

import activity
from block_catalog import ADAPTIVE_IMAGE_TYPES, ADAPTIVE_VIDEO_TYPES, FIXED_ORDER_TYPES, MAX_CONTAINER_DEPTH, shared_container_depth
from backgrounds import supports_background
from demo import clean_demo
from icons import clean_icon
from favicons import clean_sizes, clean_vector
from logos import clean_logo
from responsive import clean_container_layouts, clean_layout, clean_theme_style
from site_fonts import clean_fonts
from page_code import clean_page_code
from presets import TYPES, presets
from render import ASSET, HEX, LANG, SLUG

def clean(data):
    if not isinstance(data, dict):
        raise ValueError('Некорректный проект.')

    def field(obj, key, limit):
        value = obj.get(key, '')
        if not isinstance(value, str) or len(value) > limit:
            raise ValueError(f'Некорректное поле: {key}.')
        return value

    result = {key: field(data, key, limit) for key, limit in
              [('name', 140), ('title', 240), ('description', 700), ('lang', 24),
               ('base', 400), ('background', 7), ('accent', 7)]}
    if not result['name'].strip() or not LANG.fullmatch(result['lang']):
        raise ValueError('Укажите название проекта и корректный код языка.')
    if not all(HEX.fullmatch(result[k]) for k in ('background', 'accent')):
        raise ValueError('Цвет должен быть в формате #RRGGBB.')
    theme = clean_theme_style(data.get('theme_style', {}))
    if theme:
        result['theme_style'] = theme
    if custom_fonts := clean_fonts(data.get('custom_fonts', {})):
        result['custom_fonts'] = custom_fonts
    logo = clean_logo(data.get('logo', {}))
    if logo:
        asset = logo.get('asset', '')
        if asset and (not ASSET.fullmatch(asset) or asset.endswith('.mp4')):
            raise ValueError('Для логотипа выберите локальное изображение PNG, JPEG, WebP, AVIF или SVG.')
        result['logo'] = logo
    organization = data.get('organization', {})
    if not isinstance(organization, dict):
        raise ValueError('Некорректные параметры каталога.')
    details = {}
    for key, limit in [('folder', 80), ('group', 80), ('topic', 120), ('geo', 2)]:
        value = field(organization, key, limit).strip()
        if value:
            details[key] = value.upper() if key == 'geo' else value
    if 'geo' in details and not re.fullmatch(r'[A-Z]{2}', details['geo']):
        raise ValueError('Укажите GEO двухбуквенным кодом.')
    tags = organization.get('tags', [])
    if not isinstance(tags, list) or len(tags) > 12 or any(
        not isinstance(tag, str) or not 1 <= len(tag.strip()) <= 32 for tag in tags
    ):
        raise ValueError('Допустимо до 12 тегов длиной от 1 до 32 символов.')
    if tags:
        details['tags'] = list(dict.fromkeys(tag.strip() for tag in tags))
    for key in ('favorite', 'archived'):
        if organization.get(key) is True:
            details[key] = True
    if details:
        result['organization'] = details
    def add_social(target, source):
        for key, limit in [('social_title', 240), ('social_description', 700),
                           ('social_image', 80), ('social_alt', 240)]:
            value = field(source, key, limit)
            if key == 'social_image' and value and (not ASSET.fullmatch(value) or not value.endswith(('.png', '.jpg', '.webp'))):
                raise ValueError('Для карточки соцсетей выберите PNG, JPEG или WebP.')
            if value:
                target[key] = value
        card = field(source, 'twitter_card', 24)
        if card not in ('', 'summary', 'summary_large_image'):
            raise ValueError('Выберите формат карточки X.')
        if card:
            target['twitter_card'] = card

    favicon = field(data, 'favicon', 80)
    if favicon:
        if not ASSET.fullmatch(favicon) or not favicon.endswith('.png'):
            raise ValueError('Favicon должен быть файлом PNG.')
        result['favicon'] = favicon
    for key, validate in [('favicon_sizes', clean_sizes), ('favicon_vector', clean_vector)]:
        if settings := validate(data.get(key, {})):
            result[key] = settings
    add_social(result, data)
    if data.get('noindex') is True:
        result['noindex'] = True
    result['motion'] = data.get('motion') is True
    def clean_blocks(blocks, seen):
        if not isinstance(blocks, list) or len(blocks) > 100:
            raise ValueError('Допустимо до 100 блоков на странице.')
        result = []
        previous_path = []
        used_containers = set()
        for raw in blocks:
            if not isinstance(raw, dict):
                raise ValueError('Некорректный блок.')
            layout = clean_layout(raw.get('layout'))
            row = {key: field(raw, key, limit) for key, limit in
                   [('id', 32), ('kind', 20), ('title', 240), ('body', 12000),
                    ('image', 80), ('alt', 240), ('button', 100), ('url', 2000)]}
            if row['kind'] not in TYPES or not re.fullmatch(r'[a-f0-9]{32}', row['id']) or row['id'] in seen:
                raise ValueError('Некорректный тип или идентификатор блока.')
            if row['image'] and not ASSET.fullmatch(row['image']):
                raise ValueError('Некорректное имя медиафайла.')
            mobile_video = field(raw, 'mobile_video', 80)
            if mobile_video:
                if (row['kind'] not in ADAPTIVE_VIDEO_TYPES or not row['image'].endswith('.mp4')
                        or not ASSET.fullmatch(mobile_video) or not mobile_video.endswith('.mp4')):
                    raise ValueError('Для мобильной копии сначала выберите основной ролик MP4.')
                row['mobile_video'] = mobile_video
            path = raw.get('containers', [])
            if (not isinstance(path, list) or len(path) > MAX_CONTAINER_DEPTH
                    or any(not isinstance(ident, str) or not re.fullmatch(r'[a-f0-9]{32}', ident)
                           for ident in path)
                    or len(set(path)) != len(path) or (path and row['kind'] in FIXED_ORDER_TYPES)):
                raise ValueError('Некорректная вложенность контейнеров.')
            new_containers = path[shared_container_depth(previous_path, path):]
            if used_containers.intersection(new_containers):
                raise ValueError('Блоки контейнера должны идти подряд.')
            used_containers.update(new_containers)
            previous_path = path
            if path:
                row['containers'] = path.copy()
            if row['kind'] == 'header' and (tagline := field(raw, 'tagline', 160).strip()):
                row['tagline'] = tagline
            if row['kind'] == 'hero' and (overline := field(raw, 'overline', 160).strip()):
                row['overline'] = overline
            if row['kind'] == 'demo' and 'demo' in raw:
                demo = clean_demo(raw['demo'])
                if demo:
                    row['demo'] = demo
            if row['kind'] == 'svg_icon' and 'icon' in raw:
                row['icon'] = clean_icon(raw['icon'])
            if row['kind'] == 'custom_html' and 'code' in raw:
                code = raw['code']
                if not isinstance(code, dict):
                    raise ValueError('Некорректные данные редактора кода.')
                row['code'] = {key: field(code, key, 12000) for key in ('css', 'js')}
            for settings in layout.values():
                if settings.get('background') and not supports_background(row['kind']):
                    raise ValueError('Фоновые слои поддерживаются для баннеров и контентных блоков.')
                image = settings.get('image')
                if image and (row['kind'] not in ADAPTIVE_IMAGE_TYPES or row['image'].endswith('.mp4')
                              or not ASSET.fullmatch(image) or image.endswith('.mp4')):
                    raise ValueError('Для адаптивного изображения выберите PNG, JPEG, WebP, AVIF или SVG.')
                if settings.get('crop_ratio') and (row['kind'] not in ADAPTIVE_IMAGE_TYPES or row['image'].endswith('.mp4')):
                    raise ValueError('Пропорции кадра доступны для блока с изображением.')
            seen.add(row['id'])
            if layout:
                row['layout'] = layout
            result.append(row)
        return result

    seen = set()
    result['blocks'] = clean_blocks(data.get('blocks'), seen)
    def add_page_settings(page, raw):
        layout = clean_container_layouts(raw.get('container_layout', {}), page['blocks'])
        if layout:
            page['container_layout'] = layout
        if code := clean_page_code(raw.get('page_code', {})):
            page['page_code'] = code
    add_page_settings(result, data)
    pages = data.get('pages', [])
    if not isinstance(pages, list) or len(pages) > 30:
        raise ValueError('Допустимо до 30 дополнительных страниц.')
    if pages:
        slugs = {'index', 'con', 'prn', 'aux', 'nul', *(f'com{i}' for i in range(1, 10)),
                 *(f'lpt{i}' for i in range(1, 10))}
        result['pages'] = []
        for raw in pages:
            if not isinstance(raw, dict):
                raise ValueError('Некорректная страница.')
            page = {key: field(raw, key, limit) for key, limit in
                    [('slug', 64), ('name', 140), ('title', 240), ('description', 700), ('lang', 24)]}
            slug = page['slug']
            if not SLUG.fullmatch(slug) or slug in slugs or not page['name'].strip() or not LANG.fullmatch(page['lang']):
                raise ValueError('Проверьте имя, язык и уникальность адреса страницы.')
            slugs.add(slug)
            page['blocks'] = clean_blocks(raw.get('blocks'), seen)
            add_page_settings(page, raw)
            add_social(page, raw)
            if raw.get('noindex') is True:
                page['noindex'] = True
            translation = field(raw, 'translation_of', 64)
            if translation:
                page['translation_of'] = translation
            result['pages'].append(page)
        by_slug = {page['slug']: page for page in result['pages']}
        locales = {}
        for page in result['pages']:
            original = page.get('translation_of')
            if not original:
                continue
            reference = result if original == 'index' else by_slug.get(original)
            if not reference or original == page['slug'] or reference.get('translation_of'):
                raise ValueError('Языковая версия должна ссылаться на исходную страницу.')
            known = locales.setdefault(original, {reference['lang'].casefold()})
            if page['lang'].casefold() in known:
                raise ValueError('Для этой страницы уже есть версия на выбранном языке.')
            known.add(page['lang'].casefold())
    if len(json.dumps(result, ensure_ascii=False).encode()) > 1_400_000:
        raise ValueError('Размер структуры проекта превышает 1,4 МБ.')
    return result

class Conflict(ValueError):
    pass

class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.assets = self.root / 'assets'
        self.assets.mkdir(parents=True, exist_ok=True)
        self.database = self.root / 'studio.sqlite3'
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, body TEXT NOT NULL,
                    updated TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS history (
                    project TEXT NOT NULL, revision INTEGER NOT NULL, body TEXT NOT NULL,
                    updated TEXT NOT NULL, PRIMARY KEY(project, revision)
                );
                CREATE TABLE IF NOT EXISTS initialized (flag INTEGER PRIMARY KEY);
            """)
            db.execute('BEGIN IMMEDIATE')
            activity.create_tables(db)
            if not db.execute('SELECT 1 FROM initialized WHERE flag=1').fetchone():
                for project in presets()[:3]:
                    self.insert(db, project)
                db.execute('INSERT INTO initialized VALUES (1)')
            if db.execute('INSERT OR IGNORE INTO initialized VALUES (2)').rowcount:
                activity.backfill(db)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    @staticmethod
    def insert(db, project, action='created'):
        project = clean(project)
        ident = uuid4().hex
        occurred = datetime.now(UTC).isoformat()
        db.execute('INSERT INTO projects VALUES (?,?,?,?,1)', (ident, project['name'], json.dumps(project), occurred))
        activity.record(db, ident, 1, action, occurred)
        return ident

    def list(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT id,name,updated,revision,json_extract(body,'$.organization.archived') AS archived "
                'FROM projects ORDER BY updated DESC')]

    def get(self, ident):
        with self.connect() as db:
            return self.get_in_transaction(db, ident)

    @staticmethod
    def get_in_transaction(db, ident):
        row = db.execute('SELECT body,revision FROM projects WHERE id=?', (ident,)).fetchone()
        if not row:
            raise KeyError('Проект не найден.')
        return dict(id=ident, revision=row['revision'], **json.loads(row['body']))

    def create(self, project, action='created'):
        with self.connect() as db:
            ident = self.insert(db, project, action)
        return self.get(ident)

    def save(self, ident, data, expected, action='saved'):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            return self.save_in_transaction(db, ident, data, expected, action)

    @staticmethod
    def save_in_transaction(db, ident, data, expected, action='saved'):
        project = clean(data)
        body = json.dumps(project)
        row = db.execute('SELECT * FROM projects WHERE id=?', (ident,)).fetchone()
        if not row:
            raise KeyError('Проект не найден.')
        if type(expected) is not int or row['revision'] != expected:
            raise Conflict('Проект изменён в другом окне. Скопируйте несохранённый текст и откройте проект заново.')
        if row['body'] != body:
            db.execute('INSERT INTO history VALUES (?,?,?,?)',
                       (ident, row['revision'], row['body'], row['updated']))
            occurred = datetime.now(UTC).isoformat()
            db.execute('UPDATE projects SET name=?,body=?,updated=?,revision=revision+1 WHERE id=?',
                       (project['name'], body, occurred, ident))
            activity.record(db, ident, expected + 1, action, occurred)
            db.execute('DELETE FROM history WHERE project=? AND revision<=?', (ident, expected - 50))
        return dict(id=ident, revision=expected + (row['body'] != body), **project)

    def history(self, ident):
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT revision,updated FROM history WHERE project=? ORDER BY revision DESC', (ident,))]

    def snapshot(self, ident, revision, include_current=False):
        query = 'SELECT body,revision FROM history WHERE project=? AND revision=?'
        parameters = (ident, revision)
        if include_current:
            query += ' UNION ALL SELECT body,revision FROM projects WHERE id=? AND revision=?'
            parameters += (ident, revision)
        with self.connect() as db:
            row = db.execute(query, parameters).fetchone()
        if not row:
            raise KeyError('Версия не найдена.')
        return dict(id=ident, revision=row['revision'], **json.loads(row['body']))

    def restore(self, ident, revision, expected):
        return self.save(ident, self.snapshot(ident, revision), expected, 'restored')
