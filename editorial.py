"""Review content across local pages and apply revision-checked text changes."""
from collections import defaultdict
import re

from block_catalog import IMAGE_LIST_TYPES, LINK_LIST_TYPES, PAIR_TYPES, VARIANTS
from block_markup import table_rows
import content_quality
from keywords import tokens
from render import ASSET, pairs
from storage import Conflict, clean

BODY_FIELDS = {'background_video', 'animated_background', 'particle_layer', 'hero', 'text', 'features', 'facts', 'faq', 'steps', 'notice', 'image', 'video', 'footer', 'rich_text', 'card', 'pros_cons', 'tabs'}

def text_kind(kind):
    return VARIANTS[kind].renderer if kind in VARIANTS else kind


def pages(project):
    return [project, *project.get('pages', [])]

def review(project, query=''):
    warnings = []
    repetitions = defaultdict(list)
    for page in pages(project):
        slug = page.get('slug', '')
        label = page['name']
        language = page['lang'].split('-')[0].casefold()
        words = 0
        for block in page['blocks']:
            kind = block['kind']
            body = block['body'].strip()
            if text_kind(kind) in BODY_FIELDS and kind != 'footer':
                normalized = tokens(body)
                words += len(normalized)
                if len(normalized) >= 12:
                    repetitions[(language, ' '.join(normalized))].append((slug, label, block['title']))
            if kind in IMAGE_LIST_TYPES:
                invalid = [line for line in body.splitlines() if line.strip() and
                           (not pairs(line) or not ASSET.fullmatch(pairs(line)[0][0].strip())
                            or pairs(line)[0][0].strip().endswith('.mp4'))]
                if invalid:
                    warnings.append(dict(page=label, message=f'{block["title"] or kind}: неверных имён файлов — {len(invalid)}.'))
            if text_kind(kind) == 'data_table' and body and not table_rows(body):
                warnings.append(dict(page=label, message=f'{block["title"] or kind}: проверьте число столбцов и кавычки.'))
            if kind in PAIR_TYPES:
                missing = sum(1 for line in body.splitlines() if line.strip() and
                              (len(pairs(line)) != 1 or not all(part.strip() for part in pairs(line)[0])))
                if missing:
                    warnings.append(dict(page=label, message=f'{block["title"] or kind}: неполных строк — {missing}.'))
        if not words:
            warnings.append(dict(page=label, message='В содержательных блоках нет основного текста.'))
    duplicate_groups = []
    for locations in repetitions.values():
        if len({slug for slug, _, _ in locations}) >= 2:
            duplicate_groups.append([dict(page=label, block=title) for _, label, title in locations][:20])
    return dict(pages=len(pages(project)), warnings=warnings[:100], duplicates=duplicate_groups[:50],
                quality=content_quality.audit(project, query))

def replace_text(project, options):
    search = options.get('find')
    replacement = options.get('replacement')
    scope = options.get('scope', 'all')
    if (not isinstance(search, str) or not search.strip() or len(search) > 300 or
            not isinstance(replacement, str) or len(replacement) > 1000 or scope not in ('all', 'page')):
        raise ValueError('Введите непустой текст поиска и корректную замену.')
    if scope == 'page' and not isinstance(options.get('page', ''), str):
        raise ValueError('Некорректная страница.')
    match = re.compile(re.escape(search), 0 if options.get('match_case') is True else re.IGNORECASE)
    changes = []
    total = 0

    def change(entry, key, label, owner, transform=None):
        nonlocal total
        before = entry[key]
        after, count = match.subn(lambda _: replacement, before) if transform is None else transform(before)
        if not count or after == before:
            return
        entry[key] = after
        total += count
        if len(changes) < 80:
            first_change = next((index for index, (left, right) in enumerate(zip(before, after))
                                 if left != right), min(len(before), len(after)))
            start = max(0, first_change - 90)
            prefix = '…' if start else ''
            changes.append(dict(page=owner['name'], field=label, count=count,
                                before=prefix + before[start:start + 280], after=prefix + after[start:start + 280]))

    def link_captions(value):
        output = []
        count = 0
        for line in value.splitlines(keepends=True):
            if '|' in line:
                caption, destination = line.split('|', 1)
                if match.search(caption) and any(mark in replacement for mark in ('|', '\r', '\n')):
                    raise ValueError('Замена в названии ссылки не может менять её структуру.')
                caption, matches = match.subn(lambda _: replacement, caption)
                line = caption + '|' + destination
                count += matches
            output.append(line)
        return ''.join(output), count

    for page in pages(project):
        if scope == 'page' and page.get('slug', '') != options.get('page', ''):
            continue
        for key, label in [('title', 'SEO-заголовок'), ('description', 'Метаописание')]:
            change(page, key, label, page)
        for block in page['blocks']:
            for key, label in [('title', 'Заголовок блока'), ('alt', 'Описание изображения'), ('button', 'Текст кнопки')]:
                change(block, key, label, page)
            if block['kind'] in LINK_LIST_TYPES:
                change(block, 'body', 'Названия ссылок', page, link_captions)
            elif text_kind(block['kind']) in BODY_FIELDS:
                change(block, 'body', 'Текст блока', page)
    clean(project)
    return dict(total=total, changes=changes)

def edit(store, options):
    project = store.get(options.get('id'))
    revision = options.get('revision')
    if type(revision) is not int or project['revision'] != revision:
        raise Conflict('Проект изменился. Откройте поиск заново.')
    report = replace_text(project, options)
    if options.get('apply') is True and report['total']:
        report['project'] = store.save(project['id'], project, revision, 'replaced')
    return report
