"""Site-wide checks for the generated HTML files and internal navigation."""
from collections import Counter
from html.parser import HTMLParser
import re
from urllib.parse import unquote, urlsplit

from block_catalog import LINK_LIST_TYPES
from render import asset_path, block_media_names, audit, canonical, indexable, pairs, page_data, render

class PageMarkup(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get('id'):
            self.ids.append(attrs['id'])
        if tag == 'a' and attrs.get('href'):
            self.links.append(attrs['href'])

def normalized(text):
    return re.sub(r'\s+', ' ', text.strip()).casefold()


def rendered_pages(project, directory):
    slugs = [''] + [page['slug'] for page in project.get('pages', [])]
    pages = {}
    for slug in slugs:
        name = slug + '.html' if slug else 'index.html'
        markup = PageMarkup()
        markup.feed(render(project, directory, slug=slug)[0])
        pages[name] = (slug, page_data(project, slug), markup)
    return pages


def local_destination_exists(name, address, pages):
    filename = ('index.html' if address.path == '/' else unquote(address.path).lstrip('/')) or name
    destination = pages.get(filename)
    return bool(destination and (not address.fragment or unquote(address.fragment) in destination[2].ids))


def check_site(project, directory):
    pages = rendered_pages(project, directory)
    titles = Counter(normalized(page['title']) for _, page, _ in pages.values())
    descriptions = Counter(normalized(page['description']) for _, page, _ in pages.values())

    findings = []
    for name, (slug, page, markup) in pages.items():
        checks = audit(project, directory, slug)
        for check, passed in checks:
            if not passed:
                findings.append(dict(page=name, message=check, level='warning'))
        for label, value, counts in (('заголовок', page['title'], titles), ('метаописание', page['description'], descriptions)):
            key = normalized(value)
            if key and counts[key] > 1:
                findings.append(dict(page=name, message=f'Повторяется {label} на нескольких страницах.', level='warning'))
        ids = Counter(markup.ids)
        for duplicate in sorted(key for key, count in ids.items() if count > 1):
            findings.append(dict(page=name, message=f'Повторяющийся ID: {duplicate}', level='warning'))
        for target in sorted(set(markup.links)):
            address = urlsplit(target)
            if address.scheme or address.netloc:
                continue
            if not local_destination_exists(name, address, pages):
                findings.append(dict(page=name, message=f'Внутренняя ссылка недоступна: {target}', level='error'))
        known_paths = set(pages)
        for block in page['blocks']:
            candidate_links = [block['url']] if block['button'] else []
            if block['kind'] in LINK_LIST_TYPES:
                candidate_links += [value.strip() for _, value in pairs(block['body'])]
            for target in set(candidate_links):
                if target.endswith('.html') and re.fullmatch(r'[a-z0-9-]+\.html', target) and target not in known_paths:
                    findings.append(dict(page=name, message=f'Указана отсутствующая страница: {target}', level='error'))
            for filename in block_media_names(block):
                if not asset_path(filename, directory):
                    findings.append(dict(page=name, message=f'Недоступный медиафайл: {filename}', level='error'))
    excluded = [name for name, (_, page, _) in pages.items() if not indexable(page)]
    return dict(pages=len(pages), findings=findings[:300], total=len(findings),
                indexing=dict(public_address=bool(canonical(project)), excluded=excluded))
