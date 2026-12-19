"""Editable, revision-checked keyword plans derived from imported datasets."""
import json
import re

import keywords
import research
from presets import block, project
from render import SLUG
from storage import Conflict

PAGE_SIZE = 15


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS cluster_plans(
        dataset TEXT PRIMARY KEY, revision INTEGER NOT NULL, body TEXT NOT NULL
    )''')


def read_plan(db, ident):
    if not isinstance(ident, str) or not re.fullmatch(r'[0-9a-f]{32}', ident):
        raise ValueError('Выберите набор запросов.')
    row = db.execute('SELECT revision,body FROM cluster_plans WHERE dataset=?', (ident,)).fetchone()
    if row:
        return row['revision'], json.loads(row['body'])
    dataset = research.get_dataset(db, ident)
    return 0, [dict(group, page='') for group in keywords.clusters(dataset['rows'])]


def listing(revision, groups, offset, query):
    if type(offset) is not int or not 0 <= offset <= research.MAX_ROWS:
        raise ValueError('Некорректная страница плана.')
    if not isinstance(query, str) or len(query) > 500:
        raise ValueError('Укажите поисковый фильтр длиной до 500 символов.')
    needle = ' '.join(keywords.tokens(query))
    matches = [group for group in groups if not needle or any(
        needle in ' '.join(keywords.tokens(value))
        for value in (group['label'], group['page'], *(row['query'] for row in group['queries']))
    )]
    return dict(revision=revision, total=len(matches), groups=matches[offset:offset + PAGE_SIZE],
                destinations=[{key: group[key] for key in ('id', 'label', 'language', 'kind', 'page')}
                              for group in groups])


def group_by_id(groups, ident):
    if type(ident) is not int or ident < 1:
        raise ValueError('Выберите кластер.')
    match = next((group for group in groups if group['id'] == ident), None)
    if match is None:
        raise KeyError('Кластер не найден.')
    return match


def label(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 500:
        raise ValueError('Введите название кластера длиной до 500 символов.')
    return value.strip()


def future_page(value):
    if not isinstance(value, str) or len(value) > 64 or (value and not SLUG.fullmatch(value)):
        raise ValueError('Адрес страницы должен состоять из строчных латинских букв, цифр и дефисов.')
    if re.fullmatch(r'404|con|prn|aux|nul|(?:com|lpt)[1-9]', value):
        raise ValueError('Выберите свободный адрес будущей страницы.')
    return value


def move(groups, origin, options):
    queries = options.get('queries')
    if (not isinstance(queries, list) or not 1 <= len(queries) <= research.MAX_ROWS or
        any(not isinstance(query, str) for query in queries)):
        raise ValueError('Выберите запросы для переноса.')
    chosen = set(queries)
    incoming = [row for row in origin['queries'] if row['query'] in chosen]
    if len(incoming) != len(chosen):
        raise ValueError('Запросы должны принадлежать выбранному кластеру.')
    remaining = [row for row in origin['queries'] if row['query'] not in chosen]
    if options.get('destination') is None:
        ident = max(group['id'] for group in groups) + 1 if remaining else origin['id']
        destination = dict(id=ident, label=label(options.get('label')), language=origin['language'],
                           kind=origin['kind'], queries=[], page='')
        groups.append(destination)
    else:
        destination = group_by_id(groups, options['destination'])
        if (destination is origin or destination['language'].casefold() != origin['language'].casefold()
            or destination['kind'] != origin['kind']):
            raise ValueError('Выберите другой кластер с тем же языком и намерением.')
    destination['queries'].extend(incoming)
    if remaining:
        origin['queries'] = remaining
    else:
        if not destination['page']:
            destination['page'] = origin['page']
        groups.remove(origin)


def edit(db, ident, options):
    revision, groups = read_plan(db, ident)
    if type(options.get('revision')) is not int or options['revision'] != revision:
        raise Conflict('План изменился. Откройте актуальную версию.')
    origin = group_by_id(groups, options.get('group'))
    action = options.get('action')
    if action == 'details':
        name = label(options.get('label'))
        page = future_page(options.get('page'))
        if page and any(group is not origin and group['page'] == page for group in groups):
            raise ValueError('Этот адрес уже назначен другому кластеру.')
        if (origin['label'], origin['page']) == (name, page):
            return revision
        origin.update(label=name, page=page)
    elif action == 'move':
        move(groups, origin, options)
    else:
        raise ValueError('Неизвестное действие.')
    db.execute('''INSERT INTO cluster_plans VALUES (?,?,?)
                  ON CONFLICT(dataset) DO UPDATE SET revision=excluded.revision,body=excluded.body''',
               (ident, revision + 1, json.dumps(groups, ensure_ascii=False)))
    return revision + 1


def draft_site(db, ident, expected, name):
    revision, groups = read_plan(db, ident)
    if type(expected) is not int or expected != revision:
        raise Conflict('План изменился. Откройте актуальную версию.')
    if not isinstance(name, str) or not name.strip() or len(name) > 140:
        raise ValueError('Укажите название проекта длиной до 140 символов.')
    assigned = [group for group in groups if group['page']]
    home = next((group for group in assigned if group['page'] == 'index'), None)
    other = [group for group in assigned if group is not home]
    if not assigned or len(other) > 30:
        raise ValueError('Назначьте адрес хотя бы одному кластеру. Допустимо до 30 дополнительных страниц.')
    name = name.strip()
    home_title = home['label'][:240] if home else name
    result = project(name, '', '#192125', '#ffc678',
                     [block('header', name), block('hero', home_title)])
    result.update(lang=(home or assigned[0])['language'], title=home_title)
    result['pages'] = [
        dict(slug=group['page'], name=group['label'][:140], title=group['label'][:240],
             description='', lang=group['language'],
             blocks=[block('header', name), block('hero', group['label'][:240])])
        for group in other
    ]
    return result
