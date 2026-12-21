from copy import deepcopy
from uuid import uuid4

from block_catalog import LINK_LIST_TYPES
from presets import block
from render import has_block_anchor, page_data

def change_page(store, data):
    project = store.get(data.get('id'))
    prepare_page(project, data)
    return store.save(project['id'], project, data.get('revision'), 'page_changed')


def prepare_page(project, data):
    """Apply page changes to the supplied working copy without persistence."""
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
            for key in ('container_layout', 'page_code'):
                if source.get(key):
                    entry[key] = deepcopy(source[key])
            for key in ('social_title', 'social_description', 'social_image', 'social_alt', 'twitter_card', 'noindex'):
                if source.get(key):
                    entry[key] = source[key]
            if action == 'localize':
                entry['lang'] = data.get('language')
                entry['translation_of'] = source.get('translation_of') or source_slug or 'index'
            anchors = {}
            for content in entry['blocks']:
                original = content['id']
                content['id'] = uuid4().hex
                if has_block_anchor(content):
                    anchors[f'#block-{original}'] = f'#block-{content["id"]}'
            for content in entry['blocks']:
                content['url'] = anchors.get(content['url'], content['url'])
                if content['kind'] in LINK_LIST_TYPES:
                    rows = []
                    for row in content['body'].splitlines(keepends=True):
                        caption, separator, destination = row.partition('|')
                        target = destination.strip()
                        if separator and target in anchors:
                            destination = destination.replace(target, anchors[target], 1)
                        rows.append(caption + separator + destination)
                    content['body'] = ''.join(rows)
        else:
            entry = dict(title=name, description='', lang=project['lang'],
                         blocks=[block('header', project['name']), block('hero', name)])
        pages.append(dict(entry, slug=slug, name=name))
    else:
        raise ValueError('Неизвестное действие со страницей.')
