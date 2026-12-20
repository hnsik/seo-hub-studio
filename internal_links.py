"""Suggest contextual links between pages in the same project."""
from collections import defaultdict
from urllib.parse import unquote, urljoin, urlsplit

from editorial import text_kind
from keywords import STOP, tokens
from link_manager import locations
from presets import block
from render import canonical, indexable, page_data
from storage import Conflict

def filename(slug):
    return (slug or 'index') + '.html'

def page_terms(page):
    parts = [page['title'], page['description']]
    for item in page['blocks']:
        if text_kind(item['kind']) in {'hero', 'text', 'features', 'steps', 'faq', 'facts', 'rich_text', 'card'}:
            parts.extend((item['title'], item['body']))
    return {word for part in parts for word in tokens(part) if len(word) >= 3 and word not in STOP}


def local_page(base, address):
    """Map authored or exported destinations to the corresponding project file."""
    if not address or address.startswith(('#', '?')):
        return ''
    try:
        root = urlsplit(base or 'https://local.invalid/')
        original = urlsplit(address)
        if not base and (original.scheme or original.netloc):
            return ''
        parts = urlsplit(urljoin(root.geturl(), address))
        if parts.scheme != root.scheme or parts.netloc.lower() != root.netloc.lower():
            return ''
        if not (parts.path or '/').startswith(root.path):
            return ''
        path = (parts.path or '/')[len(root.path):]
    except ValueError:
        return ''
    return unquote(path) or 'index.html'


def authored_graph(project):
    base = canonical(project)
    incoming = defaultdict(set)
    outgoing = defaultdict(set)
    for page, _, _, _, address in locations(project):
        source = filename(page.get('slug'))
        target = local_page(base, address)
        if target and target != source:
            outgoing[source].add(target)
            if indexable(page):
                incoming[target].add(source)
    return incoming, outgoing


def suggestions(project, slug, *, manual=False):
    current = page_data(project, slug)
    incoming, outgoing = authored_graph(project)
    used = outgoing[filename(slug)]
    terms = page_terms(current)
    language = current['lang'].split('-')[0].lower()
    result = []
    for target in [project, *project.get('pages', [])]:
        target_slug = target.get('slug', '')
        name = filename(target_slug)
        if (target_slug == slug or name in used or not indexable(target)
                or target['lang'].split('-')[0].lower() != language):
            continue
        shared = sorted(terms & page_terms(target))
        if shared or manual:
            result.append(dict(slug=target_slug, name=target['name'], url=name,
                               common=shared[:8], matches=len(shared), incoming=sorted(incoming[name])))
    result.sort(key=lambda item: (-item['matches'], len(item['incoming']), item['name'].casefold()))
    return result if manual else result[:20]


def apply(store, raw):
    project = store.get(raw.get('id'))
    slug = raw.get('page', '')
    picks = raw.get('targets')
    revision = raw.get('revision')
    if type(revision) is not int or revision != project['revision']:
        raise Conflict('Страница изменилась. Обновите список ссылок.')
    if not isinstance(slug, str) or not isinstance(picks, list) or not 1 <= len(picks) <= 20:
        raise ValueError('Выберите страницы для добавления.')
    candidates = suggestions(project, slug, manual=raw.get('manual') is True)
    allowed = {item['slug']: item for item in candidates}
    if any(not isinstance(pick, str) or pick not in allowed for pick in picks):
        raise ValueError('Список предложений изменился. Обновите его.')
    lines = []
    for pick in dict.fromkeys(picks):
        item = allowed[pick]
        caption = ' '.join(item['name'].replace('|', ' ').split())
        lines.append(caption + '|' + item['url'])
    blocks = page_data(project, slug)['blocks']
    position = next((i for i, item in enumerate(blocks) if item['kind'] == 'footer'), len(blocks))
    blocks.insert(position, block('links', 'Читайте также', '\n'.join(lines)))
    return store.save(project['id'], project, revision, 'links_changed')
