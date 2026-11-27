"""Built-in block variants and their shared editing and rendering rules."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Variant:
    label: str
    renderer: str
    media: str = ''


VARIANTS = {
    'sticky_header': Variant('Закреплённая шапка', 'header'),
    'mobile_header': Variant('Мобильная шапка', 'header'),
    'navigation': Variant('Навигация', 'navigation'),
    'language_selector': Variant('Выбор языка', 'language_selector'),
    'fullscreen_hero': Variant('Полноэкранный баннер', 'hero', 'image'),
    'split_hero': Variant('Баннер в две колонки', 'hero', 'image'),
    'image_banner': Variant('Баннер с изображением', 'hero', 'image'),
    'background_video': Variant('Фоновое видео', 'background_video', 'video'),
    'animated_background': Variant('Анимированный фон', 'animated_background'),
    'particle_layer': Variant('Слой частиц', 'particle_layer'),
    'video_banner': Variant('Видеобаннер', 'hero', 'video'),
    'rich_text': Variant('Форматированный текст', 'rich_text'),
    'gallery': Variant('Галерея изображений', 'gallery', 'gallery'),
    'demo': Variant('Демонстрация', 'demo', 'video'),
    'button': Variant('Кнопка', 'button'),
    'button_group': Variant('Группа кнопок', 'navigation'),
    'feature_card': Variant('Карточка особенности', 'card'),
    'feature_grid': Variant('Сетка особенностей', 'features'),
    'icon_card': Variant('Карточка со значком', 'card', 'image'),
    'svg_icon': Variant('SVG-значок', 'svg_icon'),
    'info_card': Variant('Информационная карточка', 'card'),
    'statistics': Variant('Статистика', 'facts'),
    'pros_cons': Variant('Плюсы и минусы', 'pros_cons'),
    'accordion': Variant('Аккордеон', 'faq'),
    'tabs': Variant('Вкладки', 'tabs'),
    'image_comparison': Variant('Сравнение изображений', 'gallery', 'gallery'),
    'carousel': Variant('Карусель изображений', 'gallery', 'gallery'),
    'breadcrumbs': Variant('Хлебные крошки', 'navigation'),
    'contents': Variant('Оглавление', 'contents'),
    'related_articles': Variant('Связанные статьи', 'links'),
    'article_card': Variant('Карточка статьи', 'card', 'image'),
    'article_grid': Variant('Сетка статей', 'article_grid'),
    'author': Variant('Об авторе', 'card', 'image'),
    'sources': Variant('Источники', 'links'),
    'last_updated': Variant('Дата обновления', 'date'),
    'warning': Variant('Предупреждение', 'notice'),
    'age_restriction': Variant('Возрастное ограничение', 'notice'),
    'responsible_gaming': Variant('Ответственная игра', 'notice'),
    'affiliate_disclosure': Variant('Партнёрское раскрытие', 'notice'),
    'legal_links': Variant('Правовые ссылки', 'links'),
    'spacer': Variant('Отступ', 'spacer'),
    'custom_html': Variant('HTML-фрагмент', 'custom_html'),
    'data_table': Variant('Таблица с заголовком', 'data_table'),
    'data_table_plain': Variant('Таблица без заголовка', 'data_table'),
    'developer_info': Variant('Информация о разработчике', 'card'),
}

IMAGE_LIST_TYPES = {key for key, value in VARIANTS.items() if value.media == 'gallery'}

ADAPTIVE_IMAGE_TYPES = {'hero', 'image', 'text', *(key for key, value in VARIANTS.items() if value.media == 'image')}
ADAPTIVE_VIDEO_TYPES = {'video', *(key for key, value in VARIANTS.items() if value.media == 'video')}

HERO_TYPES = {'hero', *(key for key, value in VARIANTS.items() if value.renderer == 'hero')}
LINK_LIST_TYPES = {'links', *(key for key, value in VARIANTS.items()
                              if value.renderer in {'links', 'navigation', 'article_grid'})}
PAIR_TYPES = {'facts', 'faq', 'features', 'glossary', 'timeline', *LINK_LIST_TYPES,
              *(key for key, value in VARIANTS.items() if value.renderer in {'facts', 'features', 'faq', 'pros_cons', 'tabs'})}


FIXED_ORDER_TYPES = {*HERO_TYPES, 'header', 'sticky_header', 'mobile_header', 'footer', 'mobile_cta'}
MAX_CONTAINER_DEPTH = 4


def shared_container_depth(left, right):
    for index, (first, second) in enumerate(zip(left, right)):
        if first != second:
            return index
    return min(len(left), len(right))

def editor_catalog():
    return {kind: {'renderer': spec.renderer, 'media': spec.media} for kind, spec in VARIANTS.items()}
