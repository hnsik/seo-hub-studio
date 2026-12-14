"""Reviewable, revision-bound mobile adjustments for the editable page model."""
from copy import deepcopy

from block_catalog import FIXED_ORDER_TYPES, VARIANTS
from block_markup import semantic_table, table_rows
from render import mobile_media, page_data, pairs
from storage import Conflict

GROUPS = {
    'containers': 'Контейнеры в одну колонку', 'cards': 'Карточки и галереи в одну колонку',
    'navigation': 'Вертикальное меню', 'tables': 'Таблицы для узкого экрана', 'media': 'Адаптация изображений и видео',
    'text': 'Размеры текста', 'dimensions': 'Фиксированные размеры и смещения',
}


def layout_proposals(page):
    proposals = []

    def record(group, target, ident, title, detail, previous, updates):
        patch = {key: value for key, value in updates.items() if previous.get(key) != value}
        if patch:
            proposals.append(dict(group=group, target=target, id=ident, title=title, detail=detail, patch=patch))

    for index, (ident, profiles) in enumerate(page.get('container_layout', {}).items(), start=1):
        mobile = profiles.get('mobile', {})
        source = mobile or profiles.get('tablet') or profiles.get('desktop', {})
        if source.get('mode') == 'grid' and source.get('columns', 1) > 1:
            updates = dict(source, columns=1)
        elif source.get('mode') == 'flex' and source.get('direction') == 'row':
            updates = dict(source, direction='column')
        else:
            continue
        record('containers', 'container', ident, f'Контейнер {index}', 'Один столбец на смартфоне', mobile, updates)

    for block in page['blocks']:
        ident, block_type = block['id'], block['kind']
        kind = VARIANTS[block_type].renderer if block_type in VARIANTS else block_type
        mobile = block.get('layout', {}).get('mobile', {})
        if mobile.get('hidden'):
            continue
        title = block['title'] or kind

        def add(group, detail, **updates):
            record(group, 'block', ident, title, detail, mobile, updates)

        if (kind in {'features', 'article_grid', 'gallery'} and block_type not in {'carousel', 'image_comparison'}
                and len(pairs(block['body'])) > 1):
            add('cards', 'Одна колонка карточек', columns=1)
        if kind == 'navigation' and block_type != 'breadcrumbs' and len(pairs(block['body'])) > 1:
            add('navigation', 'Вертикальный список и ссылки высотой от 44 px', nav_stack=True)
        table = semantic_table(block)
        if table is not None:
            # A spanning cell can occupy a column in one or more subsequent rows.
            add('tables', 'Горизонтальная прокрутка внутри таблицы', table_phone='scroll')
        elif kind == 'data_table' and (rows := table_rows(block['body'])):
            fits = len(rows[0]) <= 3
            add('tables', 'Перенос текста по ширине блока' if fits else 'Горизонтальная прокрутка внутри таблицы',
                table_phone='fit' if fits else 'scroll')
        if kind in {'hero', 'image', 'text', 'video'} and any(alt is not None for _, alt in mobile_media(block)):
            add('media', 'Пропорции медиа сохранены по ширине блока', fit_media=True)
        if 'text_size' in mobile and mobile['text_size'] < 16:
            add('text', f'Основной текст {mobile["text_size"]} → 16 px', text_size=16)
        if 'heading_size' in mobile and mobile['heading_size'] > 36:
            add('text', f'Заголовок {mobile["heading_size"]} → 36 px', heading_size=36)
        if block_type not in FIXED_ORDER_TYPES and block_type != 'divider':
            if mobile.get('min_width', 0) > 320:
                add('dimensions', 'Минимальная ширина 320 px или меньше', min_width=min(320, mobile.get('max_width', 320)))
            if 'height' in mobile or 'max_height' in mobile:
                add('dimensions', 'Высота определяется содержимым', height=None, max_height=None)
            if mobile.get('position') == 'relative' and mobile.get('relative_offset'):
                add('dimensions', 'Снять вертикальное смещение блока', relative_offset=None)
    return proposals


def selection(store, data):
    project = store.get(data.get('id'))
    slug = data.get('page', '')
    revision = data.get('revision')
    if not isinstance(slug, str) or type(revision) is not int:
        raise ValueError('Укажите страницу и ревизию проекта.')
    if revision != project['revision']:
        raise Conflict('Проект изменился. Откройте актуальный план адаптации.')
    return project, slug, layout_proposals(page_data(project, slug))


def plan(store, data):
    _, _, proposals = selection(store, data)
    return {'groups': [dict(id=key, label=label, items=[dict(title=row['title'], detail=row['detail'])
                        for row in proposals if row['group'] == key])
                       for key, label in GROUPS.items() if any(row['group'] == key for row in proposals)]}


def proposed_project(store, data):
    project, slug, proposals = selection(store, data)
    selected = data.get('groups')
    if (not isinstance(selected, list) or len(selected) > len(GROUPS) or
            any(not isinstance(key, str) or key not in GROUPS for key in selected)):
        raise ValueError('Выберите предлагаемые группы исправлений.')
    chosen = [row for row in proposals if row['group'] in selected]
    result = deepcopy(project)
    patch_page(page_data(result, slug), chosen)
    return result, slug, len(chosen)


def patch_page(page, chosen):
    """Apply reviewed layout suggestions to an in-memory page."""
    blocks = {block['id']: block for block in page['blocks']}
    for row in chosen:
        ident = row['id']
        profiles = (page['container_layout'][ident] if row['target'] == 'container'
                    else blocks[ident].setdefault('layout', {}))
        mobile = profiles.setdefault('mobile', {})
        for key, value in row['patch'].items():
            if value is None:
                mobile.pop(key, None)
            else:
                mobile[key] = value


def apply(store, data):
    project, _, count = proposed_project(store, data)
    if not count:
        raise ValueError('Выберите хотя бы одно доступное изменение.')
    return store.save(project['id'], project, data['revision'], 'mobile_layout_applied')
