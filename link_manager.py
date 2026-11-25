"""Inventory and revision-checked editing of authored links."""
from block_catalog import HERO_TYPES, LINK_LIST_TYPES
from render import external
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

def update(store, data):
    project = store.get(data.get('id'))
    revision = data.get('revision')
    if type(revision) is not int or revision != project['revision']:
        raise Conflict('Проект изменился. Откройте менеджер ссылок заново.')
    url = data.get('url')
    if not isinstance(url, str) or not 1 <= len(url) <= 2000 or '|' in url:
        raise ValueError('Введите корректный адрес ссылки.')
    pages = {'index.html', *(page['slug'] + '.html' for page in project.get('pages', []))}
    for page, block, index, _, old_url in locations(project):
        if (page.get('slug', '') != data.get('slug', '') or block['id'] != data.get('block')
                or index != data.get('line')):
            continue
        anchors = {'#top': HERO_TYPES, '#about': {'text'}}
        valid_anchor = any(
            item['kind'] in anchors.get(url, ())
            or (item['kind'] in {'text', 'rich_text'} and item['title'] and url == '#block-' + item['id'])
            for item in page['blocks']
        )
        if not (external(url) or url in pages or valid_anchor):
            raise ValueError('Выберите HTTP(S), существующую страницу или доступный якорь.')
        if old_url != data.get('previous'):
            raise Conflict('Адрес ссылки изменился.')
        if index is None:
            block['url'] = url
        else:
            lines = block['body'].splitlines(keepends=True)
            line = lines[index].rstrip('\r\n')
            lines[index] = line.partition('|')[0] + '|' + url + lines[index][len(line):]
            block['body'] = ''.join(lines)
        return store.save(project['id'], project, revision)
    raise KeyError('Ссылка не найдена.')
