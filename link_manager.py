"""Inventory and revision-checked editing of authored links."""
from block_catalog import HERO_TYPES, LINK_LIST_TYPES
from render import external, has_block_anchor
from storage import Conflict

def locations(project):
    for page in [project, *project.get('pages', [])]:
        for block in page['blocks']:
            if block['button'] and block['url']:
                yield page, block, None, block['button'], block['url']
            if block['kind'] in LINK_LIST_TYPES:
                for index, line in enumerate(block['body'].splitlines(keepends=True)):
                    caption, separator, url = line.rstrip('\r\n').partition('|')
                    if separator and url.strip():
                        yield page, block, index, caption.strip(), url.strip()

def listing(project, query='', offset=0):
    if not isinstance(query, str) or len(query) > 300 or type(offset) is not int or offset < 0:
        raise ValueError('Некорректные параметры поиска.')
    rows = [
        dict(page=page['name'], slug=page.get('slug', ''), block=block['id'], line=index,
             caption=caption, url=url, kind='external' if external(url) else 'local')
        for page, block, index, caption, url in locations(project)
        if query.casefold() in (caption + ' ' + url).casefold()
    ]
    return dict(total=len(rows), items=rows[offset:offset + 40])

def valid_destination(page, known_paths, url):
    anchors = {'#top': HERO_TYPES, '#about': {'text'}}
    return bool(external(url) or url in known_paths or any(
        entry['kind'] in anchors.get(url, ())
        or (has_block_anchor(entry) and url == '#block-' + entry['id'])
        for entry in page['blocks']
    ))


def update(store, data):
    return update_many(store, dict(data, selected=[data]))


def update_many(store, data):
    project = store.get(data.get('id'))
    revision = data.get('revision')
    if type(revision) is not int or revision != project['revision']:
        raise Conflict('Проект изменился. Откройте менеджер ссылок заново.')
    url = data.get('url')
    if not isinstance(url, str) or not 1 <= len(url) <= 2000 or '|' in url:
        raise ValueError('Введите корректный адрес ссылки.')
    selected = data.get('selected')
    if not isinstance(selected, list) or not 1 <= len(selected) <= 100:
        raise ValueError('Выберите от 1 до 100 ссылок.')
    inventory = {(page.get('slug', ''), block['id'], index): (page, block, old_url)
                 for page, block, index, _, old_url in locations(project)}
    pages = {'index.html', *(page['slug'] + '.html' for page in project.get('pages', []))}
    edits = {}
    for item in selected:
        if not isinstance(item, dict) or not isinstance(item.get('slug', ''), str) or not isinstance(item.get('block'), str):
            raise ValueError('Некорректная ссылка.')
        index = item.get('line')
        if index is not None and (type(index) is not int or index < 0):
            raise ValueError('Некорректная строка ссылки.')
        key = item.get('slug', ''), item['block'], index
        if key not in inventory:
            raise KeyError('Ссылка не найдена.')
        if key in edits:
            raise ValueError('Ссылка выбрана несколько раз.')
        page, block, old_url = inventory[key]
        if not valid_destination(page, pages, url):
            raise ValueError('Выберите HTTP(S), существующую страницу или доступный якорь на каждой странице.')
        if old_url != item.get('previous'):
            raise Conflict('Адрес ссылки изменился.')
        edits[key] = block
    for (_, _, index), block in edits.items():
        if index is None:
            block['url'] = url
        else:
            lines = block['body'].splitlines(keepends=True)
            line = lines[index].rstrip('\r\n')
            lines[index] = line.partition('|')[0] + '|' + url + lines[index][len(line):]
            block['body'] = ''.join(lines)
    return store.save(project['id'], project, revision, 'links_changed')
