"""Plan technical fixes and component replacements without changing the selected sites."""
from copy import deepcopy
import json
from textwrap import shorten
from urllib.parse import urlsplit

from block_catalog import HERO_TYPES, LINK_LIST_TYPES
import bulk_styles
import components
from editorial import pages
from link_manager import locations, valid_destination
from render import asset_path, block_images, canonical, external, has_block_anchor, pairs
from storage import clean

MAX_BLOCKS = 100
BLOCK_FIELDS = {'title': 'заголовок', 'body': 'текст', 'image': 'медиа', 'alt': 'альтернативный текст',
                'url': 'адрес ссылки', 'button': 'надпись на кнопке'}
COMPONENT_SETTINGS = {'demo': ('demo', 'параметры демонстрации'), 'svg_icon': ('icon', 'параметры значка')}


def site_paths(project):
    return {'index.html', *(page['slug'] + '.html' for page in project.get('pages', []))}


def component(store, ident):
    with store.connect() as db:
        return components.instantiate(db, ident)


def compatible_blocks(store, options):
    source = component(store, options.get('component'))
    projects = bulk_styles.selected_projects(store, options.get('projects'))
    query, offset = options.get('query', ''), options.get('offset', 0)
    if not isinstance(query, str) or len(query) > 300 or type(offset) is not int or offset < 0:
        raise ValueError('Проверьте фильтры блоков.')
    needle = query.strip().casefold()
    items = [dict(project=project['id'], block=block['id'], name=project['name'],
                  page=page['name'], title=block['title'] or block['kind'])
             for project in projects.values() for page in pages(project) for block in page['blocks']
             if block['kind'] == source['kind'] and needle in ' '.join(
                 (project['name'], page['name'], block['title'], block['kind'])).casefold()]
    return dict(total=len(items), items=items[offset:offset + 40])


def replace_components(store, projects, options):
    source = component(store, options.get('component'))
    targets = options.get('blocks')
    if not isinstance(targets, list) or not 1 <= len(targets) <= MAX_BLOCKS:
        raise ValueError('Выберите от 1 до 100 блоков.')
    if any(not isinstance(target, dict) or not isinstance(target.get('project'), str)
           or not isinstance(target.get('block'), str) for target in targets):
        raise ValueError('Некорректный блок.')
    selected = {(target['project'], target['block']) for target in targets}
    if len(selected) != len(targets):
        raise ValueError('Блок выбран несколько раз.')
    source.pop('layout', None)
    if any(not asset_path(name, store.assets) for name, _ in block_images(source)):
        raise ValueError('В сохранённом компоненте отсутствуют медиафайлы.')
    planned, found = [], set()
    for original in projects.values():
        cloned = deepcopy(original)
        available = site_paths(cloned)
        changes = []
        for page in pages(cloned):
            for old in page['blocks']:
                key = (cloned['id'], old['id'])
                if key not in selected:
                    continue
                found.add(key)
                if old['kind'] != source['kind']:
                    raise ValueError('Компонент и выбранный блок должны быть одного типа.')
                replacement = dict(old, **{field: source[field] for field in BLOCK_FIELDS})
                if has_block_anchor(old) and not has_block_anchor(replacement):
                    raise ValueError('Выбранный текстовый блок потеряет цель для ссылок.')
                destinations = [replacement['url']] if replacement['button'] and replacement['url'] else []
                if replacement['kind'] in LINK_LIST_TYPES:
                    destinations += [url.strip() for _, url in pairs(replacement['body']) if url.strip()]
                if any(not valid_destination(page, available, url) for url in destinations):
                    raise ValueError(f'В компоненте есть ссылка, недоступная на странице «{page["name"]}».')
                for field, caption in BLOCK_FIELDS.items():
                    if replacement[field] != old[field]:
                        changes.append(dict(page=page['name'], label=f'{old["title"] or old["kind"]} · {caption}',
                                            before=old[field], after=replacement[field]))
                if source['kind'] in COMPONENT_SETTINGS:
                    field, caption = COMPONENT_SETTINGS[source['kind']]
                    before, after = old.get(field), source.get(field)
                    if before != after:
                        changes.append(dict(page=page['name'], label=f'{old["title"] or old["kind"]} · {caption}',
                                            before=json.dumps(before, ensure_ascii=False) if before else '',
                                            after=json.dumps(after, ensure_ascii=False) if after else ''))
                    if after:
                        replacement[field] = deepcopy(after)
                    else:
                        replacement.pop(field, None)
                        old.pop(field, None)
                old.update(replacement)
        if changes:
            planned.append((original, cloned, changes))
    if found != selected:
        raise ValueError('Все блоки должны принадлежать выбранным проектам.')
    return planned


def snippet(text, width):
    result = shorten(text, width=width, placeholder='…')
    return text.strip()[:width - 1] + '…' if result == '…' else result


def repair(project, rules):
    changes = []

    def change(owner, key, replacement, page, caption):
        previous = owner[key]
        if previous != replacement:
            owner[key] = replacement
            changes.append(dict(page=page['name'], label=caption, before=previous, after=replacement))

    if 'metadata' in rules:
        for page in pages(project):
            heroes = [block for block in page['blocks'] if block['kind'] in HERO_TYPES]
            if len(heroes) == 1 and not heroes[0]['title'].strip():
                change(heroes[0], 'title', page['name'], page, 'Заголовок H1')
            if not page['title'].strip():
                name = next((block['title'] for block in heroes if block['title'].strip()), page['name'])
                change(page, 'title', snippet(name, 60), page, 'SEO-заголовок')
            if not page['description'].strip():
                description = next((block['body'] for block in page['blocks']
                                    if block['kind'] in HERO_TYPES | {'text'} and block['body'].strip()), '')
                if description:
                    change(page, 'description', snippet(description, 160), page, 'Метаописание')
    if 'links' in rules and canonical(project):
        root = urlsplit(canonical(project))
        available = site_paths(project)
        for page, block, index, label, url in list(locations(project)):
            if not external(url):
                continue
            target = urlsplit(url)
            if target.scheme != root.scheme or target.netloc.casefold() != root.netloc.casefold() or target.query or target.fragment:
                continue
            filename = 'index.html' if target.path in ('', '/') else target.path.removeprefix('/')
            if filename not in available:
                continue
            if index is None:
                change(block, 'url', filename, page, f'Ссылка: {label}')
            else:
                lines = block['body'].splitlines(keepends=True)
                line = lines[index].rstrip('\r\n')
                lines[index] = line.partition('|')[0] + '|' + filename + lines[index][len(line):]
                block['body'] = ''.join(lines)
                changes.append(dict(page=page['name'], label=f'Ссылка: {label}', before=url, after=filename))
    return changes


def prepare(store, options):
    projects = bulk_styles.selected_projects(store, options.get('projects'))
    if options.get('mode') == 'component':
        return replace_components(store, projects, options)
    if options.get('mode') != 'technical':
        raise ValueError('Выберите режим обновления.')
    rules = options.get('rules')
    if not isinstance(rules, list) or not rules or any(rule not in ('metadata', 'links') for rule in rules):
        raise ValueError('Отметьте исправления для применения.')
    planned = []
    for original in projects.values():
        cloned = deepcopy(original)
        changes = repair(cloned, rules)
        if changes:
            planned.append((original, cloned, changes))
    return planned


def preview(store, options):
    result = []
    for original, updated, changes in prepare(store, options):
        clean(updated)
        result.append(dict(id=original['id'], name=original['name'], count=len(changes),
                           changes=[dict(item, before=item['before'][:500], after=item['after'][:500])
                                    for item in changes[:100]]))
    return result


def apply(store, options):
    planned = [(original, clean(updated)) for original, updated, _ in prepare(store, options)]
    action = 'components_changed' if options['mode'] == 'component' else 'technical_fixed'
    return bulk_styles.commit(store, planned, action)
