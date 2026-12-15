"""Prepare local review snapshots. No network, deployment or project writes."""
from copy import deepcopy
import json

from ai_content import target, LIMITS
from importer import import_file
from pages import prepare_page
from presets import block, presets, project
from render import page_data
from storage import clean


ROLES = {
    'read-only': (),
    'research': ('run_geo_research', 'get_research_results'),
    'content-editor': ('update_content', 'propose_content_change', 'generate_content'),
    'design-editor': ('add_block', 'update_block', 'move_block', 'remove_block', 'update_theme'),
    'project-manager': ('create_project', 'duplicate_project', 'create_from_template', 'localize_project',
                        'request_rollback', 'import_website', 'build_site', 'create_backup'),
    'deployment-request': ('request_deployment',),
}
OPERATIONS = {name: role for role, names in ROLES.items() for name in names}
NEW = {'create_project', 'duplicate_project', 'create_from_template', 'import_website'}
ARCHIVES = {'build_site', 'create_backup'}
DESTRUCTIVE = {'remove_block', 'request_rollback'}
PROVIDERS = {'vercel': 'Vercel', 'cloudflare': 'Cloudflare Pages', 'github': 'GitHub Pages', 'sftp': 'SFTP'}
EDITABLE = {'text', 'hero', 'facts', 'features', 'steps', 'faq', 'notice', 'quote', 'checklist',
            'glossary', 'timeline', 'comparison', 'divider', 'header', 'footer', 'contact', 'rich_text',
            'info_card', 'feature_card', 'statistics', 'pros_cons', 'accordion'}
STYLE = {'padding', 'text_size', 'heading_size', 'text_color', 'background_color', 'align', 'width', 'hidden'}


def text(value, limit, required=False):
    if (not isinstance(value, str) or len(value) > limit or '\0' in value or required and not value.strip()):
        raise ValueError(f'Проверьте текст поля. Допускается до {limit} символов.')
    value.encode('utf-8')
    return value


def describe(doc):
    return f"{doc['name']} · {doc['lang']} · страниц {len(doc.get('pages', []))+1} · блоков на главной {len(doc['blocks'])}"


def position(index, limit):
    if type(index) is not int or not 0 <= index <= limit:
        raise ValueError('Проверьте позицию блока. Нумерация начинается с нуля.')
    return index


def block_info(item, index):
    return f"{index+1}. {item['kind']} · {item['title']}\n{item['body']}"


def prepare(db, ident, source, operation, args):
    doc = deepcopy(source)
    slug = text(args.get('slug', ''), 64)
    if args.get("block_id") is not None:
        text(args["block_id"], 128, True)
    page = page_data(doc, slug)
    items = page['blocks']
    before = describe(source)
    after = ''
    extra = {}
    if operation in NEW:
        name = text(args['name'], 140, True).strip()
        if operation == 'duplicate_project':
            doc.pop('organization', None)
            doc.update(name=name, base='')
        elif operation == 'create_project':
            doc = project(name, text(args['description'], 700), '#131a2c', '#6b7dff',
                          [block('header', name), block('hero', name, args['description']), block('footer', name)])
            doc['lang'] = args['language']
        elif operation == 'create_from_template':
            template = args['template']
            doc = next((item for item in presets() if item['name'] == template), None)
            if not doc:
                raise ValueError('Выберите шаблон из списка list_templates.')
            doc.update(name=name, title=name)
            for item in doc['blocks']:
                if item['title'] == template:
                    item['title'] = name
            extra['template'] = template
        else:
            raw = text(args['html'], 100000, True).encode()
            if len(raw) > 128 * 1024:
                raise ValueError('Допустимо до 128 КиБ локальной разметки.')
            doc = import_file(raw)
            doc['name'] = name
        after = 'Отдельный проект · ' + describe(doc)
        if 'template' in extra:
            after += '\nШаблон · ' + extra['template']
    elif operation == 'request_rollback':
        version = args['version']
        if type(version) is not int or version < 1:
            raise ValueError('Укажите номер сохранённой версии.')
        row = db.execute('SELECT body FROM history WHERE project=? AND revision=?', (ident, version)).fetchone()
        if not row:
            raise KeyError('Версия проекта отсутствует в истории.')
        doc = json.loads(row['body'])
        after = f'Вернуть версию {version} отдельным сохранением\n{describe(doc)}'
        extra['version'] = version
    elif operation == 'localize_project':
        slug = args['new_slug']
        prepare_page(doc, {'action': 'localize', 'slug': slug, 'name': args['name'],
                           'language': args['language'], 'from': args['slug']})
        after = f"Новая страница · {slug} · {args['language']} · {args['name']}\nПеревод текста выполняется отдельно."
    elif operation == 'generate_content':
        field = args['field']
        container, key = target(page, field, args.get('block_id'))
        if container is not page and container['kind'] in ('custom_html', 'code'):
            raise ValueError('Выберите текстовый блок.')
        if field == 'alt' and not container.get('image'):
            raise ValueError('У блока нет изображения.')
        before = container[key]
        after = text(args['goal'], 2000, True)
        extra['content_field'] = field
    elif operation == 'request_deployment':
        if args['provider'] not in PROVIDERS:
            raise ValueError('Выберите поддерживаемый способ публикации.')
        extra['provider'] = args['provider']
        after = 'Открыть настройки ' + PROVIDERS[args['provider']] + '. Публикацию нужно подтвердить отдельно.'
    elif operation in ARCHIVES:
        after = 'Скачать ZIP статического сайта' if operation == 'build_site' else 'Скачать ZIP проекта с локальными медиа'
    elif operation == 'update_theme':
        before = f"Фон {doc['background']} · акцент {doc['accent']}"
        for field in ('background', 'accent'):
            if args.get(field) is not None:
                doc[field] = args[field]
        after = f"Фон {doc['background']} · акцент {doc['accent']}"
    elif operation == 'update_content':
        field = args['field']
        key_id = args.get('block_id')
        container, key = target(page, field, key_id)
        if container is not page and container['kind'] in ('custom_html', 'code'):
            raise ValueError('Изменяйте пользовательский код только в локальном редакторе.')
        before = container[key]
        after = text(args['candidate'], LIMITS[field])
        container[key] = after
        extra['content_field'] = field
    elif operation == 'add_block':
        if args['kind'] not in EDITABLE:
            raise ValueError('Этот тип блока недоступен для добавления через MCP.')
        index = position(args.get('index') if args.get('index') is not None else len(items), len(items))
        added = block(args['kind'], text(args['title'], 240), text(args['body'], 12000))
        items.insert(index, added)
        after = block_info(added, index)
    elif operation in ('update_block', 'move_block', 'remove_block'):
        index = next((n for n, item in enumerate(items) if item['id'] == args['block_id']), None)
        if index is None:
            raise KeyError('Блок отсутствует на указанной странице.')
        item = items[index]
        before = block_info(item, index)
        if operation == 'remove_block':
            if len(items) <= 1:
                raise ValueError('На странице должен остаться хотя бы один блок.')
            items.pop(index)
            for container in item.get('containers', []):
                if not any(container in b.get('containers', []) for b in items):
                    page.get('container_layout', {}).pop(container, None)
            after = 'Убрать блок со страницы. Предыдущая версия останется в истории.'
        elif operation == 'move_block':
            dest = position(args['index'], len(items)-1)
            items.insert(dest, items.pop(index))
            after = block_info(item, dest)
        else:
            profile, changes = args['profile'], args['changes']
            if (profile not in ('mobile', 'tablet', 'desktop') or not isinstance(changes, dict)
                    or not changes or set(changes)-STYLE):
                raise ValueError('Проверьте профиль и настройки оформления блока.')
            layout = item.setdefault('layout', {}).setdefault(profile, {})
            def settings():
                return profile + ' · ' + json.dumps({k: layout.get(k) for k in changes}, ensure_ascii=False)
            before = settings()
            for k, value in changes.items():
                if value is None:
                    layout.pop(k, None)
                else:
                    layout[k] = value
            after = settings()
    else:
        raise ValueError('Неизвестная операция MCP.')
    doc = clean(doc)
    if operation not in NEW | ARCHIVES | {'request_deployment', 'generate_content'} and doc == clean(source):
        raise ValueError('Предложение совпадает с текущей версией.')
    return doc, dict(original=before, candidate=after, slug=slug, **extra)
