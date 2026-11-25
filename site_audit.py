"""Site-wide checks for the generated HTML files and internal navigation."""
from collections import Counter
from html.parser import HTMLParser
import re
from urllib.parse import unquote, urlsplit

from block_catalog import LINK_LIST_TYPES
from render import asset_path, block_images, audit, canonical, indexable, pairs, page_data, render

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

def check_site(project, directory):
    slugs = [''] + [page['slug'] for page in project.get('pages', [])]
    pages = {}
    titles, descriptions = Counter(), Counter()
    for slug in slugs:
        page = page_data(project, slug)
        name = slug + '.html' if slug else 'index.html'
        markup = PageMarkup()
        markup.feed(render(project, directory, slug=slug)[0])
        titles[normalized(page['title'])] += 1
        descriptions[normalized(page['description'])] += 1
        pages[name] = (slug, page, markup)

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
            filename = ('index.html' if address.path == '/' else unquote(address.path).lstrip('/')) or name
            destination = pages.get(filename)
            if destination is None or address.fragment and unquote(address.fragment) not in destination[2].ids:
                findings.append(dict(page=name, message=f'Внутренняя ссылка недоступна: {target}', level='error'))
        known_paths = set(pages)
        for block in page['blocks']:
            candidate_links = [block['url']] if block['button'] else []
            if block['kind'] in LINK_LIST_TYPES:
                candidate_links += [value.strip() for _, value in pairs(block['body'])]
            for target in set(candidate_links):
                if target.endswith('.html') and re.fullmatch(r'[a-z0-9-]+\.html', target) and target not in known_paths:
                    findings.append(dict(page=name, message=f'Указана отсутствующая страница: {target}', level='error'))
            for filename, _ in block_images(block):
                if not asset_path(filename, directory):
                    findings.append(dict(page=name, message=f'Недоступный медиафайл: {filename}', level='error'))
    excluded = [name for name, (_, page, _) in pages.items() if not indexable(page)]
    return dict(pages=len(pages), findings=findings[:300], total=len(findings),
                indexing=dict(public_address=bool(canonical(project)), excluded=excluded))
