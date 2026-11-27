"""Reusable user components backed by the same validator as project blocks."""
import json
from uuid import uuid4

from block_catalog import LINK_LIST_TYPES
from presets import project
from render import page_data
from storage import Conflict, clean

def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS components(
        id TEXT PRIMARY KEY, name TEXT NOT NULL, body TEXT NOT NULL
    )''')

def listing(db, single_only=False):
    where = " WHERE json_type(body,'$.blocks') IS NULL" if single_only else ''
    return [dict(row) for row in db.execute('SELECT id,name FROM components' + where + ' ORDER BY name,id')]

def valid_name(name):
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValueError('Укажите название компонента.')
    return name.strip()


def save_content(db, name, content):
    ident = uuid4().hex
    db.execute('INSERT INTO components VALUES (?,?,?)', (ident, name, json.dumps(content)))
    return dict(id=ident, name=name)


def save(db, site, raw):
    name = valid_name(raw.get('name'))
    slug = raw.get('page', '')
    if not isinstance(slug, str):
        raise ValueError('Укажите страницу компонента.')
    block = next((item for item in page_data(site, slug)['blocks'] if item['id'] == raw.get('block')), None)
    if block is None:
        raise KeyError('Блок не найден.')
    content = {key: value for key, value in block.items() if key != 'containers'}
    return save_content(db, name, content)


def read(db, ident):
    if not isinstance(ident, str):
        raise ValueError('Некорректный компонент.')
    row = db.execute('SELECT body FROM components WHERE id=?', (ident,)).fetchone()
    if row is None:
        raise KeyError('Компонент не найден.')
    return json.loads(row['body'])


def normalize(content):
    data = dict(project('Component', '', '#000000', '#ffffff', content['blocks']),
                container_layout=content.get('container_layout', {}))
    validated = clean(data)
    if not validated['blocks']:
        raise ValueError('Компонент должен содержать блоки.')
    return {key: validated[key] for key in ('blocks', 'container_layout') if key in validated}


def save_group(db, name, content):
    return save_content(db, valid_name(name), normalize(content))


def instantiate(db, ident):
    body = read(db, ident)
    if 'blocks' in body:
        raise ValueError('Для массовой замены нужен компонент из одного блока.')
    return normalize({'blocks': [dict(body, id=uuid4().hex)]})['blocks'][0]


def remap(content):
    ids = {block['id']: uuid4().hex for block in content['blocks']}
    anchors = {'#block-' + old: '#block-' + new for old, new in ids.items()}
    container_ids = dict.fromkeys(ident for block in content['blocks'] for ident in block.get('containers', ()))
    containers = {ident: uuid4().hex for ident in container_ids}
    result = []
    for original in content['blocks']:
        block = dict(original, id=ids[original['id']])
        block['url'] = anchors.get(block['url'], block['url'])
        if 'containers' in block:
            block['containers'] = [containers[ident] for ident in block['containers']]
        if block['kind'] in LINK_LIST_TYPES:
            lines = []
            for line in block['body'].splitlines():
                label, separator, url = line.partition('|')
                lines.append(label + separator + anchors.get(url.strip(), url))
            block['body'] = '\n'.join(lines)
        result.append(block)
    return {'blocks': result, 'container_layout': {
        containers[ident]: profile for ident, profile in content.get('container_layout', {}).items()}}


def bundle(db, ident):
    body = read(db, ident)
    return normalize(body if 'blocks' in body else {'blocks': [body]})


def insert(store, raw, content):
    slug = raw.get('page', '')
    if not isinstance(slug, str):
        raise ValueError('Укажите страницу для вставки.')
    data = store.get(raw.get('id'))
    if type(raw.get('revision')) is not int or data['revision'] != raw['revision']:
        raise Conflict('Проект изменился. Откройте актуальную версию.')
    page = page_data(data, slug)
    if len(page['blocks']) + len(content['blocks']) > 100:
        raise ValueError('После вставки на странице должно быть не больше 100 блоков.')
    added = remap(content)
    page['blocks'].extend(added['blocks'])
    if added['container_layout']:
        page.setdefault('container_layout', {}).update(added['container_layout'])
    saved = store.save(data['id'], data, data['revision'])
    return {'project': saved, 'first': added['blocks'][0]['id']}
