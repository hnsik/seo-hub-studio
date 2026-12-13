"""Reviewable, restricted edits to the structured project model."""
from collections import Counter
import json
import re
from secrets import token_hex
from threading import Lock
from time import monotonic

import ai_content
import api_spend
from block_catalog import HERO_TYPES
from presets import block
from render import page_data
from responsive import FONTS
from storage import clean, Conflict

INSTRUCTIONS = """Ты помощник по дизайну. Ответ — только JSON-массив от 1 до 12 операций из списка.
Каждая операция — объект {"op":"тип"} или {"op":"тип","value":"значение"}.
background, accent, text принимают value формата #RRGGBB. font принимает system, serif или mono.
faq принимает top или bottom. page принимает короткое название новой страницы без разметки.
Без value доступны darken (затемнить фон), hero (увеличить баннер), compact (уменьшить отступы на телефоне),
table (пустая таблица характеристик), aviation (авиационная палитра).
Выбирай только запрошенные операции. При неизвестной команде верни []. Не создавай код, ссылки и факты."""

EXAMPLES = {
    'сделай фон темнее': {'op': 'darken'},
    'измени основной цвет на изумрудный': {'op': 'accent', 'value': '#047857'},
    'увеличь главный баннер': {'op': 'hero'},
    'добавь таблицу характеристик': {'op': 'table'},
    'перемести faq': {'op': 'faq', 'value': 'top'},
    'перемести faq вниз': {'op': 'faq', 'value': 'bottom'},
    'сделай мобильную версию компактнее': {'op': 'compact'},
    'измени шрифт': {'op': 'font', 'value': 'serif'},
    'добавь новую страницу': {'op': 'page', 'value': 'Новая страница'},
    'переработай дизайн в авиационной тематике': {'op': 'aviation'},
}


def offline(command):
    edits = []
    for line in command.splitlines():
        text = line.strip().rstrip('.').strip()
        if not text:
            continue
        if text.lower() in EXAMPLES:
            edits.append(EXAMPLES[text.lower()])
        elif match := re.fullmatch(r'(фон|акцент|текст) (#[a-f0-9]{6})', text.lower()):
            field = {'фон': 'background', 'акцент': 'accent', 'текст': 'text'}[match[1]]
            edits.append(dict(op=field, value=match[2]))
        elif match := re.fullmatch(r'шрифт (system|serif|mono)', text.lower()):
            edits.append(dict(op='font', value=match[1]))
        elif match := re.fullmatch('добавь страницу (.+)', text, re.I):
            edits.append(dict(op='page', value=match[1].strip()))
        else:
            raise ValueError('Неизвестная локальная команда. Используйте примеры под полем задания.')
    return edits


def cloud(store, project, page, data, goal):
    provider, model, key, limit = ai_content.configuration(data)
    context = dict(background=project['background'], accent=project['accent'],
                   font=project.get('theme_style', {}).get('font', 'system'),
                   blocks=Counter(row['kind'] for row in page['blocks']))
    with api_spend.bind(store, project['id'], 'text', data):
        answer = ai_content.generate(provider, model, key, limit, INSTRUCTIONS,
                                     json.dumps(dict(context=context, command=goal), ensure_ascii=False))
    try:
        return json.loads(answer)
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError('Провайдер вернул некорректный план. Изменения отменены.') from exc


def insert_content(rows, item, first=False):
    index = 0 if first else len(rows)
    if first:
        while index < len(rows) and rows[index]['kind'] in HERO_TYPES | {'header', 'sticky_header', 'mobile_header'}:
            index += 1
    else:
        while index and rows[index-1]['kind'] in {'footer', 'mobile_cta'}:
            index -= 1
    rows.insert(index, item)


def transform(project, slug, edits):
    if not isinstance(edits, list) or not 1 <= len(edits) <= 12:
        raise ValueError('Ожидается от 1 до 12 команд.')
    candidate = clean(project)
    page = page_data(candidate, slug)
    rows = page['blocks']
    changes, pages = [], [slug]

    def setting(obj, key, value, label):
        if obj.get(key) != value:
            changes.append(f'{label} · {obj.get(key, "по умолчанию")} → {value}')
            obj[key] = value

    for edit in edits:
        if not isinstance(edit, dict) or not isinstance(edit.get('op'), str):
            raise ValueError('Неизвестная операция дизайна.')
        op, value = edit['op'], edit.get('value')
        fields = {'op', 'value'} if op in ('background', 'accent', 'text', 'font', 'faq', 'page') else {'op'}
        if set(edit) != fields or ('value' in fields and not isinstance(value, str)):
            raise ValueError('Неподдерживаемые параметры команды.')
        if op in ('background', 'accent', 'text', 'darken'):
            if op == 'darken':
                color = candidate['background']
                value = '#' + ''.join(f'{int(color[i:i+2], 16)*3//4:02x}' for i in (1, 3, 5))
                op = 'background'
            if not re.fullmatch('#[a-fA-F0-9]{6}', value):
                raise ValueError('Укажите цвет в формате #RRGGBB.')
            if op == 'text':
                for key, title in [('text_color', 'Текст сайта'), ('paragraph_color', 'Абзацы сайта')]:
                    setting(candidate.setdefault('theme_style', {}), key, value, title)
            else:
                setting(candidate, op, value, 'Фон сайта' if op == 'background' else 'Акцент сайта')
        elif op == 'font' and value in FONTS:
            setting(candidate.setdefault('theme_style', {}), 'font', value, 'Шрифт сайта')
        elif op == 'aviation':
            setting(candidate, 'background', '#081b37', 'Фон сайта')
            setting(candidate, 'accent', '#0369a1', 'Акцент сайта')
            theme = candidate.setdefault('theme_style', {})
            setting(theme, 'font', 'system', 'Шрифт сайта')
            setting(theme, 'text_color', '#f0f9ff', 'Текст сайта')
            setting(theme, 'paragraph_color', '#cfe6ff', 'Абзацы сайта')
        elif op == 'hero':
            hero = next((r for r in rows if r['kind'] in HERO_TYPES), None)
            if not hero:
                raise ValueError('На выбранной странице нет главного баннера.')
            layout = hero.setdefault('layout', {})
            for device, title, size, padding in [('desktop', 'Компьютер', 72, 80),
                                                  ('tablet', 'Планшет', 52, 56), ('mobile', 'Смартфон', 38, 36)]:
                profile = layout.setdefault(device, {})
                setting(profile, 'heading_size', min(96, max(size, profile.get('heading_size', 0)+6)),
                        title + ' · Заголовок баннера, px')
                setting(profile, 'padding', min(128, max(padding, profile.get('padding', 0)+8)),
                        title + ' · Отступ баннера, px')
        elif op == 'compact':
            for index, row in enumerate(rows, 1):
                if row['kind'] not in {'header', 'sticky_header', 'mobile_header', 'mobile_cta', 'divider'}:
                    mobile = row.setdefault('layout', {}).setdefault('mobile', {})
                    if not mobile.get('hidden') and mobile.get('padding', 24) > 16:
                        setting(mobile, 'padding', 16, f'Смартфон · Блок {index} · Отступ, px')
        elif op == 'table':
            item = block('data_table', 'Характеристики', 'Параметр|Значение\n—|—')
            insert_content(rows, item)
            changes.append('Добавить таблицу «Характеристики» с пустой строкой для данных')
        elif op == 'faq' and value in ('top', 'bottom'):
            faq = next((r for r in rows if r['kind'] in ('faq', 'accordion')), None)
            if not faq or faq.get('containers') or any('order' in s for r in rows for s in r.get('layout', {}).values()):
                raise ValueError('Нужен отдельный блок FAQ на странице без переопределений порядка блоков.')
            old = rows.index(faq)
            rows.remove(faq)
            insert_content(rows, faq, first=value == 'top')
            if rows.index(faq) != old:
                changes.append(f'Переместить FAQ с позиции {old+1} на позицию {rows.index(faq)+1}')
        elif op == 'page' and re.fullmatch(r'[^<>\x00-\x1f]{1,100}', value) and value.strip():
            existing = candidate.setdefault('pages', [])
            used = {p['slug'] for p in existing}
            address = next(f'page-{i}' for i in range(1, len(used)+2) if f'page-{i}' not in used)
            existing.append(dict(slug=address, name=value, title=value, description='', lang=page['lang'],
                                 blocks=[block('hero', value)], noindex=True))
            pages.append(address)
            changes.append(f'Добавить страницу «{value}» · {address}.html · noindex')
        else:
            raise ValueError('Эта операция дизайна не поддерживается.')
    candidate = clean(candidate)
    if candidate == clean(project):
        raise ValueError('Предложение не меняет текущий проект.')
    return candidate, changes, pages


class Drafts:
    def __init__(self):
        self.lock = Lock()
        self.entries = {}

    def prepare(self, store, data):
        if not isinstance(data.get('id'), str) or not isinstance(data.get('page', ''), str):
            raise ValueError('Укажите проект и страницу.')
        project = store.get(data['id'])
        if type(data.get('revision')) is not int or data['revision'] != project['revision']:
            raise Conflict('Редактируемая версия изменилась.')
        slug = data.get('page', '')
        page = page_data(project, slug)
        command = ai_content.text_field(data, 'goal', 2000)
        if not command:
            raise ValueError('Опишите изменения в дизайне.')
        if data.get('provider') == 'local':
            edits = offline(command)
        else:
            edits = cloud(store, project, page, data, command)
        candidate, changes, pages = transform(project, slug, edits)
        token = token_hex(16)
        with self.lock:
            self.entries = {k: v for k, v in self.entries.items() if v['expires'] > monotonic()}
            if len(self.entries) >= 4:
                self.entries.pop(next(iter(self.entries)))
            self.entries[token] = dict(expires=monotonic()+600, id=project['id'], revision=project['revision'],
                                       candidate=candidate, pages=pages)
        return dict(draft=token, changes=changes, pages=pages)

    def get(self, token):
        with self.lock:
            entry = self.entries.get(token) if isinstance(token, str) else None
            if not entry or entry['expires'] <= monotonic():
                raise KeyError('Предложение устарело. Создайте новое.')
            return entry

    def discard(self, token):
        if isinstance(token, str):
            with self.lock:
                self.entries.pop(token, None)

    def apply(self, store, data):
        entry = self.get(data.get('draft'))
        if (data.get('confirmed') is not True or data.get('id') != entry['id']
                or type(data.get('revision')) is not int or data['revision'] != entry['revision']):
            raise ValueError('Подтвердите применение изменений к исходному проекту.')
        saved = store.save(entry['id'], entry['candidate'], entry['revision'], 'design_applied')
        self.discard(data['draft'])
        return saved
