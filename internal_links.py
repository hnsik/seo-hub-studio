"""Suggest contextual links between pages in the same project."""
from keywords import STOP, tokens
from presets import block
from render import page_data, pairs
from storage import Conflict

def filename(slug):
    return (slug or 'index') + '.html'

def page_terms(page):
    parts = [page['title'], page['description']]
    for item in page['blocks']:
        if item['kind'] in {'hero', 'text', 'features', 'steps', 'faq', 'facts'}:
            parts.extend((item['title'], item['body']))
    return {word for part in parts for word in tokens(part) if len(word) >= 3 and word not in STOP}

def suggestions(project, slug):
    current = page_data(project, slug)
    used = {item['url'] for item in current['blocks'] if item['button']}
    used.update(url.strip() for item in current['blocks'] if item['kind'] == 'links'
                for _, url in pairs(item['body']))
    terms = page_terms(current)
    language = current['lang'].split('-')[0].lower()
    result = []
    for target in [project, *project.get('pages', [])]:
        target_slug = target.get('slug', '')
        name = filename(target_slug)
        if target_slug == slug or name in used or target['lang'].split('-')[0].lower() != language:
            continue
        shared = sorted(terms & page_terms(target))
        if shared:
            result.append(dict(slug=target_slug, name=target['name'], url=name,
                               common=shared[:8], matches=len(shared)))
    return sorted(result, key=lambda item: (-item['matches'], item['name'].casefold()))[:20]

def apply(store, raw):
    project = store.get(raw.get('id'))
    slug = raw.get('page', '')
    picks = raw.get('targets')
    revision = raw.get('revision')
    if type(revision) is not int or revision != project['revision']:
        raise Conflict('Страница изменилась. Обновите список ссылок.')
    if not isinstance(slug, str) or not isinstance(picks, list) or not 1 <= len(picks) <= 20:
        raise ValueError('Выберите страницы для добавления.')
    allowed = {item['slug']: item for item in suggestions(project, slug)}
    if any(not isinstance(pick, str) or pick not in allowed for pick in picks):
        raise ValueError('Список предложений изменился. Обновите его.')
    lines = []
    for pick in dict.fromkeys(picks):
        item = allowed[pick]
        caption = ' '.join(item['name'].replace('|', ' ').split())
        lines.append(caption + '|' + item['url'])
    page_data(project, slug)['blocks'].append(block('links', 'Читайте также', '\n'.join(lines)))
    return store.save(project['id'], project, revision, 'links_changed')
