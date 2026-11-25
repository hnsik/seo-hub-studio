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
        for item in pages:
            if item.get('translation_of') == slug:
                item.pop('translation_of')
    elif action in ('create', 'duplicate', 'localize'):
        name = data.get('name')
        if not isinstance(name, str) or not name.strip() or len(name) > 140:
            raise ValueError('Укажите название страницы длиной до 140 символов.')
        name = name.strip()
        if action in ('duplicate', 'localize'):
            source_slug = data.get('from', '')
            if not isinstance(source_slug, str):
                raise ValueError('Некорректный адрес исходной страницы.')
            source = page_data(project, source_slug)
            entry = {key: deepcopy(source[key]) for key in ('title', 'description', 'lang', 'blocks')}
            for key in ('social_title', 'social_description', 'social_image', 'social_alt'):
                if source.get(key):
                    entry[key] = source[key]
            if action == 'localize':
                entry['lang'] = data.get('language')
                entry['translation_of'] = source.get('translation_of') or source_slug or 'index'
            for content in entry['blocks']:
                content['id'] = uuid4().hex
        else:
            entry = dict(title=name, description='', lang=project['lang'],
                         blocks=[block('header', project['name']), block('hero', name)])
        pages.append(dict(entry, slug=slug, name=name))
    else:
        raise ValueError('Неизвестное действие со страницей.')
    return store.save(project['id'], project, data.get('revision'))
