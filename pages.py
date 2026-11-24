from copy import deepcopy
from uuid import uuid4

from presets import block
from render import page_data

def change_page(store, data):
    project = store.get(data.get('id'))
    pages = project.setdefault('pages', [])
    action = data.get('action')
    slug = data.get('slug')
    if not isinstance(slug, str) or not slug:
        raise ValueError('Укажите короткий адрес страницы, например guide.')
    if action == 'remove':
        pages.remove(page_data(project, slug))
    elif action in ('create', 'duplicate'):
        name = data.get('name')
        if not isinstance(name, str) or not name.strip() or len(name) > 140:
            raise ValueError('Укажите название страницы длиной до 140 символов.')
        name = name.strip()
        if action == 'duplicate':
            source_slug = data.get('from', '')
            if not isinstance(source_slug, str):
                raise ValueError('Некорректный адрес исходной страницы.')
            source = page_data(project, source_slug)
            entry = {key: deepcopy(source[key]) for key in ('title', 'description', 'lang', 'blocks')}
            for content in entry['blocks']:
                content['id'] = uuid4().hex
        else:
            entry = dict(title=name, description='', lang=project['lang'],
                         blocks=[block('header', project['name']), block('hero', name)])
        pages.append(dict(entry, slug=slug, name=name))
    else:
        raise ValueError('Неизвестное действие со страницей.')
    return store.save(project['id'], project, data.get('revision'))
