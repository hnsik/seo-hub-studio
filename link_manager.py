"""Inventory and revision-checked editing of authored links."""
from copy import deepcopy
import csv
from hashlib import sha256
from io import StringIO
import json
from urllib.parse import unquote_plus, urlencode, urlsplit, urlunsplit

import bulk_styles
from presets import block as new_block
from research import spreadsheet_cell
from block_catalog import HERO_TYPES, LINK_LIST_TYPES
from render import external, has_block_anchor
from storage import Conflict, clean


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
    edit_links(project, data.get('selected'), data.get('url'))
    return store.save(project['id'], project, revision, 'links_changed')


def edit_links(project, selected, url):
    if not isinstance(url, str) or not 1 <= len(url) <= 2000 or '|' in url:
        raise ValueError('Введите корректный адрес ссылки.')
    if not isinstance(selected, list) or not 1 <= len(selected) <= 100:
        raise ValueError('Выберите от 1 до 100 ссылок.')
    inventory = {(page.get('slug', ''), block['id'], index): (page, block, old_url)
                 for page, block, index, _, old_url in locations(project)}
    pages = {'index.html', *(page['slug'] + '.html' for page in project.get('pages', []))}
    edits = {}
    affected = {}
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
        affected[key[0]] = page
    for (_, _, index), block in edits.items():
        if index is None:
            block['url'] = url
        else:
            lines = block['body'].splitlines(keepends=True)
            line = lines[index].rstrip('\r\n')
            lines[index] = line.partition('|')[0] + '|' + url + lines[index][len(line):]
            block['body'] = ''.join(lines)
    return affected


PAGE_SIZE = 40
UTM = ('utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term')


def filters(options):
    query = options.get('query', '')
    offset = options.get('offset', 0)
    scope = options.get('scope', 'all')
    archived = options.get('archived', False)
    if (not isinstance(query, str) or len(query) > 300 or type(offset) is not int or offset < 0
            or scope not in ('all', 'local', 'external', 'utm') or type(archived) is not bool):
        raise ValueError('Проверьте параметры поиска в библиотеке ссылок.')
    return query.strip().casefold(), offset, scope, archived


def library_rows(db, options):
    query, _, scope, include_archived = filters(options)
    for row in db.execute('SELECT id, revision, body FROM projects ORDER BY name, id'):
        site = json.loads(row['body'])
        archived = bool(site.get('organization', {}).get('archived'))
        if archived and not include_archived:
            continue
        for page, block, index, caption, url in locations(site):
            slug = page.get('slug', '')
            if query not in ' '.join((site['name'], page['name'], slug, caption, url)).casefold():
                continue
            kind = 'external' if external(url) else 'local'
            if scope == 'utm':
                if kind != 'external' or not any(unquote_plus(pair.partition('=')[0]).lower() in UTM
                                                 for pair in urlsplit(url).query.split('&')):
                    continue
            elif scope not in ('all', kind):
                continue
            yield dict(id=row['id'], revision=row['revision'], name=site['name'], archived=archived,
                       page=page['name'], slug=slug, block=block['id'], line=index,
                       caption=caption, url=url, kind=kind)


def library(db, options):
    _, offset, _, _ = filters(options)
    items, projects = [], set()
    total = 0
    for item in library_rows(db, options):
        if offset <= total < offset + PAGE_SIZE:
            items.append(item)
        projects.add(item['id'])
        total += 1
    return dict(items=items, total=total, sites=len(projects))


def library_csv(db, options):
    output = StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(['Проект', 'Версия', 'Архив', 'Страница', 'Блок', 'Строка', 'Текст ссылки', 'Адрес'])
    for row in library_rows(db, options):
        values = [row['name'], row['revision'], 'Да' if row['archived'] else 'Нет',
                  (row['slug'] or 'index') + '.html', row['block'],
                  row['line'] + 1 if row['line'] is not None else 'Кнопка', row['caption'], row['url']]
        writer.writerow(spreadsheet_cell(v) for v in values)
        if output.tell() > 4_000_000:
            raise ValueError('Слишком большая выгрузка. Уточните поиск.')
    return output.getvalue().encode('utf-8-sig')


def tagged_destination(url, tags):
    if not isinstance(tags, dict) or tags.keys() - set(UTM) or not all(
            isinstance(v, str) and len(v) <= 200 and v.isprintable() for v in tags.values() if v != ''):
        raise ValueError('Проверьте значения UTM.')
    updates = {key: tags[key].strip() for key in UTM if tags.get(key, '').strip()}
    if not updates:
        return url
    if not isinstance(url, str) or not external(url):
        raise ValueError('Для UTM укажите внешний HTTP(S)-адрес.')
    parts = urlsplit(url)
    keep = [pair for pair in parts.query.split('&')
            if pair and unquote_plus(pair.partition('=')[0]).lower() not in updates]
    return urlunsplit(parts._replace(query='&'.join([*keep, urlencode(updates)])))


def plan(store, options):
    selected = options.get('selected')
    if not isinstance(selected, list) or not 1 <= len(selected) <= 100:
        raise ValueError('Отметьте от 1 до 100 ссылок.')
    groups = {}
    for entry in selected:
        if (not isinstance(entry, dict) or not isinstance(entry.get('id'), str)
                or type(entry.get('revision')) is not int):
            raise ValueError('Проверьте выбранные проекты и версии.')
        groups.setdefault(entry['id'], []).append(entry)
    if len(groups) > bulk_styles.MAX_PROJECTS:
        raise ValueError('Выберите до десяти проектов.')
    url = tagged_destination(options.get('url'), options.get('tags', {}))
    partner = options.get('partner', False)
    notice = options.get('notice', '')
    if type(partner) is not bool or not isinstance(notice, str) or len(notice) > 2000:
        raise ValueError('Проверьте текст партнёрского раскрытия.')
    if partner and (not isinstance(url, str) or not external(url) or not notice.strip()):
        raise ValueError('Для партнёрских ссылок укажите внешний адрес и текст раскрытия.')
    projects, preview = [], []
    for ident, entries in groups.items():
        original = store.get(ident)
        if original.get('organization', {}).get('archived'):
            raise ValueError('Архивные проекты доступны только для просмотра.')
        if any(row['revision'] != original['revision'] for row in entries):
            raise Conflict('Версия проекта изменилась. Обновите библиотеку и выберите ссылки заново.')
        updated = deepcopy(original)
        affected = edit_links(updated, entries, url)
        notices = []
        if partner:
            for slug, page in affected.items():
                if any(item['kind'] == 'affiliate_disclosure' and item['body'].strip() == notice.strip()
                       and not item.get('containers') and not any(p.get('hidden') for p in item.get('layout', {}).values())
                       for item in page['blocks']):
                    continue
                position = next((i for i, item in enumerate(page['blocks']) if item['kind'] == 'footer'),
                                len(page['blocks']))
                page['blocks'].insert(position, new_block('affiliate_disclosure', 'Партнёрская информация', notice.strip()))
                notices.append((slug or 'index') + '.html')
        if updated == original:
            continue
        clean(updated)
        projects.append((original, updated))
        changes = [dict(page=(item.get('slug') or 'index') + '.html', before=item['previous'],
                        block=item['block'], line=item.get('line')) for item in entries if item['previous'] != url]
        preview.append(dict(name=original['name'], id=ident, revision=original['revision'],
                            changes=changes, disclosures=notices))
    if not projects:
        raise ValueError('Указанные ссылки уже имеют этот адрес.')
    result = dict(projects=preview, url=url, notice=notice.strip() if partner else '')
    result['plan'] = sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    return result, projects


def apply_library(store, options):
    if options.get('confirmed') is not True:
        raise ValueError('Подтвердите изменения после просмотра.')
    preview, projects = plan(store, options)
    if options.get('plan') != preview['plan']:
        raise Conflict('Изменился план замены. Повторите предварительный просмотр.')
    backups = bulk_styles.commit(store, projects, 'links_changed')
    return dict(backups=backups, updated=[item['id'] for item in preview['projects']])


def change_history(db, ident, offset=0):
    """Compare saved locations by page, immutable block ID and line. No extra URL log."""
    if not isinstance(ident, str) or type(offset) is not int or offset < 0:
        raise ValueError('Проверьте проект и страницу истории.')
    current = db.execute('SELECT body, revision, updated FROM projects WHERE id=?', (ident,)).fetchone()
    if not current:
        raise KeyError('Проект не найден.')

    def entries(row):
        return {(p.get('slug', ''), b['id'], i): (label, url)
                for p, b, i, label, url in locations(json.loads(row['body']))}

    latest = entries(current)
    results, total = [], 0
    for previous in db.execute('SELECT body, revision, updated FROM history WHERE project=? ORDER BY revision DESC',
                               (ident,)):
        earlier = entries(previous)
        for key in dict.fromkeys([*latest, *earlier]):
            before, after = earlier.get(key), latest.get(key)
            if before == after:
                continue
            if offset <= total < offset + PAGE_SIZE:
                results.append(dict(page=(key[0] or 'index') + '.html', block=key[1], line=key[2],
                                    revision=current['revision'], updated=current['updated'],
                                    before=before, after=after))
            total += 1
        current, latest = previous, earlier
    return dict(total=total, items=results)
