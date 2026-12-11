from copy import deepcopy
from uuid import uuid4

from block_catalog import VARIANTS

TYPES = {
    'header': 'Шапка', 'hero': 'Главный баннер', 'features': 'Карточки особенностей',
    'text': 'Текст', 'image': 'Изображение', 'video': 'Видео',
    'steps': 'Как играть', 'facts': 'Характеристики', 'faq': 'FAQ',
    'links': 'Источники и ссылки', 'notice': 'Правовая информация',
    'footer': 'Подвал', 'divider': 'Разделитель',
    'quote': 'Цитата', 'glossary': 'Глоссарий', 'checklist': 'Чек-лист',
    'timeline': 'Хронология', 'comparison': 'Сравнение', 'contact': 'Контакты', 'mobile_cta': 'Закреплённая мобильная кнопка',
    **{kind: spec.label for kind, spec in VARIANTS.items()},
}

def block(kind, title='', body='', image='', button='', url=''):
    return dict(id=uuid4().hex, kind=kind, title=title, body=body, image=image,
                button=button, url=url, alt='')

THEMES = [
    ('Crash Miner', 'crash.webp', '#0b0f20', '#8c42f4', 'Шахта фиолетовых кристаллов',
     'Концепт игрового лендинга с вагонеткой, рельсами и фиолетовыми кристаллами.'),
    ('Aviamasters', 'avia.webp', '#130e29', '#9255ff', 'Авиационный лендинг',
     'Страница об Aviamasters с авиационным оформлением и разделами для обзора игры.'),
    ('Falling Pickaxe', 'pickaxe.webp', '#0b1814', '#3ad291', 'Изумрудная шахта',
     'Тематический лендинг с киркой, рудными блоками и золотым светом подземелья.'),
]
GENERIC = [
    ('Mini Landing', '#131a2c', '#6b7dff', ['hero', 'text', 'footer']),
    ('SEO Landing', '#141c24', '#58c4f5', ['header', 'hero', 'features', 'text', 'facts', 'faq', 'links', 'footer']),
    ('Game Cinematic', '#211321', '#f866b1', ['header', 'hero', 'image', 'features', 'footer']),
    ('Game Guide', '#161c15', '#b2df72', ['header', 'hero', 'steps', 'facts', 'faq', 'footer']),
    ('Demo Website', '#13192b', '#68a9ff', ['header', 'hero', 'demo', 'faq', 'footer']),
    ('Mobile First', '#201629', '#e086fd', ['hero', 'features', 'faq', 'footer']),
    ('Editorial', '#192125', '#ffc678', ['header', 'hero', 'text', 'image', 'links', 'footer']),
    ('International', '#142222', '#66dfcb', ['header', 'hero', 'text', 'faq', 'links', 'footer']),
]

def presets():
    result = []
    for name, image, background, accent, subtitle, description in THEMES:
        blocks = [
            block('header', name),
            block('hero', name, subtitle + '\n\n' + description, image, 'Об игре', '#about'),
            block('features', 'На этой странице', 'Обзор|Краткое знакомство\nМеханика|Как читать правила\nFAQ|Ответы на частые вопросы'),
            block('text', 'Об игре', description),
            block('steps', 'Как начать', 'Изучи правила на странице оператора.\nПроверь наличие официальной демонстрации.\nУчитывай местные ограничения и риски.'),
            block('facts', 'Характеристики', 'Материал|Информационный обзор\nХарактеристики игры|Ожидают подтверждения'),
            block('faq', 'Частые вопросы', 'Это игровой клиент?|Страница предназначена для чтения.\nЕсть ли демо?|Официальный демоматериал можно добавить в редакторе.'),
            block('notice', 'Ответственная игра', '18+. Азартные игры связаны с риском потери денег.'),
            block('footer', name, 'Информационная страница'),
        ]
        blocks[1]['alt'] = subtitle
        if name == 'Aviamasters':
            source = 'https://bgaming.com/games/aviamasters'
            blocks[3]['body'] = 'В игре BGaming самолёт летит по случайной траектории. Множители увеличивают значение раунда, столкновения с ракетами уменьшают его. Исход зависит от того, приземлится ли самолёт на авианосец.'
            blocks[5]['body'] = 'Разработчик|BGaming\nТип|Casual\nДата выпуска|2 июля 2024 года'
            blocks[6]['body'] = 'Что происходит в раунде?|Самолёт встречает множители и ракеты по пути к авианосцу.\nГде посмотреть демо?|Демо доступно на странице разработчика.'
            blocks[1].update(button='Демо на сайте BGaming', url=source)
            blocks.insert(-2, block('links', 'Источники', f'Aviamasters на сайте BGaming|{source}'))
        result.append(project(name, description, background, accent, blocks))
    for name, background, accent, kinds in GENERIC:
        blocks = [block(kind, name if kind in {'header', 'hero', 'footer'} else TYPES[kind],
                        default_body(kind)) for kind in kinds]
        result.append(project(name, 'Редактируемый шаблон сайта.', background, accent, blocks))
    return result

def default_body(kind):
    return {
        'hero': 'Добавьте заголовок и описание страницы.',
        'features': 'Особенность|Описание\nВозможность|Описание',
        'facts': 'Параметр|Значение', 'faq': 'Вопрос|Ответ',
        'steps': 'Описание первого шага.\nОписание второго шага.',
        'notice': 'Добавьте необходимую правовую информацию.',
        'demo': 'Демонстрационный блок. Добавьте разрешённый материал и ссылку на его источник.',
    }.get(kind, '')

def project(name, description, background, accent, blocks):
    return dict(name=name, title=name, description=description, lang='ru',
                base='', background=background, accent=accent, motion=True,
                blocks=deepcopy(blocks))
