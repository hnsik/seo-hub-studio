from html import escape
from pathlib import Path
import re
from urllib.parse import urlsplit
from zipfile import ZipFile, ZIP_DEFLATED
from io import BytesIO

from responsive import styles, visible

WEB = Path(__file__).resolve().parent / 'web'
HEX = re.compile(r'#[0-9a-fA-F]{6}\Z')
SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*\Z')
LANG = re.compile(r'[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?\Z')
ASSET = re.compile(r'(?:[a-f0-9]{64}|crash|avia|pickaxe)\.(?:webp|png|jpg|mp4)\Z')

def external(value):
    if not value or any(c.isspace() or ord(c) < 32 for c in value) or '\\' in value:
        return ''
    try:
        parsed = urlsplit(value)
        if parsed.scheme in {'http', 'https'} and parsed.hostname and not parsed.username and not parsed.password:
            return value
    except ValueError:
        pass
    return ''

def link(value):
    if re.fullmatch(r'#[a-zA-Z0-9_-]+', value):
        return value
    return external(value)

def pairs(value):
    return [tuple(row.split('|', 1)) for row in value.splitlines() if '|' in row]

def asset_path(name, directory):
    if not ASSET.fullmatch(name):
        return None
    for root in (directory, WEB / 'assets'):
        path = root / name
        if path.is_file():
            return path
    return None

def page_data(project, slug=''):
    if not slug:
        return project
    page = next((page for page in project.get('pages', []) if page['slug'] == slug), None)
    if not page:
        raise KeyError('Страница не найдена.')
    return page

def translations(project, slug=''):
    current = page_data(project, slug)
    origin = current.get('translation_of') or slug or 'index'
    reference_slug = '' if origin == 'index' else origin
    reference = page_data(project, reference_slug)
    options = [(reference_slug, reference['lang'])]
    options.extend((page['slug'], page['lang']) for page in project.get('pages', [])
                   if page.get('translation_of') == origin)
    return options if len(options) > 1 else []

def all_blocks(project):
    yield from project['blocks']
    for page in project.get('pages', []):
        yield from page['blocks']

def media_names(project):
    names = {item['image'] for item in all_blocks(project) if item['image']}
    names.update(page['social_image'] for page in [project, *project.get('pages', [])] if page.get('social_image'))
    if project.get('favicon'):
        names.add(project['favicon'])
    return names

def render(project, directory, preview=False, slug=''):
    page = page_data(project, slug)
    extra = project.get('pages', [])
    locales = translations(project, slug)
    page_links = {'index.html': ('?page=' if preview else 'index.html')}
    for item in extra:
        page_links[item['slug'] + '.html'] = '?page=' + item['slug'] if preview else item['slug'] + '.html'

    assets = set()
    sections = []
    anchor = False
    top_anchor = False
    available_anchors = {'#top'} if any(b['kind'] == 'hero' for b in page['blocks']) else set()
    if any(b['kind'] == 'text' for b in page['blocks']):
        available_anchors.add('#about')

    def page_link(value):
        if value.startswith('#') and value not in available_anchors:
            return ''
        return page_links.get(value) or link(value)
    sticky_button = False
    for b in page['blocks']:
        kind = b['kind']
        title, body = escape(b['title']), escape(b['body'])
        path = asset_path(b['image'], directory)
        media = ''
        if path:
            assets.add(path)
            source = ('/assets/' if preview else 'assets/') + path.name
            if path.suffix == '.mp4':
                media = f'<video controls preload="none" src="{source}"></video>'
            else:
                loading = 'eager' if kind == 'hero' else 'lazy'
                media = f'<img src="{source}" alt="{escape(b["alt"] or b["title"])}" loading="{loading}">'
        href = page_link(b['url'])
        button = f'<a class="cta" href="{escape(href)}">{escape(b["button"])}</a>' if href and b['button'] else ''
        block_attr = f' data-block="{b["id"]}"'
        prefix = f'<section class="{kind} wrap"{block_attr}'
        if kind == 'text' and not anchor:
            prefix += ' id="about"'
            anchor = True
        heading = f'<h2>{title}</h2>' if title else ''
        paragraph = f'<p>{body}</p>' if body else ''
        terms = [(escape(a), escape(v)) for a, v in pairs(b['body'])]
        if kind == 'header':
            nav = ''.join(f'<a href="{href}">{label}</a>' for href, label in
                          (('#top', 'Главная'), ('#about', 'Обзор')) if href in available_anchors)
            if extra:
                entries = [('index.html', 'Главная')] + [(item['slug'] + '.html', item['name']) for item in extra if not item.get('translation_of')]
                nav = ''.join(f'<a href="{page_links[ref]}">{escape(name)}</a>' for ref, name in entries)
            languages = ''
            if locales:
                language_links = []
                for locale_slug, code in locales:
                    ref = (locale_slug or 'index') + '.html'
                    current = ' aria-current="page"' if locale_slug == slug else ''
                    language_links.append(f'<a href="{page_links[ref]}" lang="{escape(code)}"{current}>{escape(code)}</a>')
                languages = '<nav class="language-links" aria-label="Languages">' + ''.join(language_links) + '</nav>'
            sections.append(f'<header{block_attr}><div class="wrap"><strong>{title}</strong><nav>{nav}</nav>{languages}{button}</div></header>')
        elif kind == 'hero':
            hero_id = '' if top_anchor else ' id="top"'
            top_anchor = True
            sections.append(f'<section class="hero"{hero_id}{block_attr}>{media}<div class="wrap"><h1>{title}</h1>{paragraph}{button}</div></section>')
        elif kind == 'features':
            cards = ''.join(f'<article><span aria-hidden="true">◇</span><h3>{a}</h3><p>{v}</p></article>' for a,v in terms)
            sections.append(f'{prefix}>{heading}<div class="cards">{cards}</div></section>')
        elif kind == 'facts':
            rows = ''.join(f'<tr><th scope="row">{a}</th><td>{v}</td></tr>' for a,v in terms)
            sections.append(f'{prefix}>{heading}<table>{rows}</table></section>')
        elif kind == 'faq':
            rows = ''.join(f'<details><summary>{a}</summary><p>{v}</p></details>' for a,v in terms)
            sections.append(f'{prefix}>{heading}{rows}</section>')
        elif kind == 'steps':
            rows = ''.join(f'<li>{escape(v)}</li>' for v in b['body'].splitlines() if v.strip())
            sections.append(f'{prefix}>{heading}<ol>{rows}</ol></section>')
        elif kind == 'links':
            links = ''.join(f'<li><a href="{escape(url)}">{escape(label)}</a></li>'
                            for label, value in pairs(b['body']) if (url := page_link(value)))
            sections.append(f'{prefix}>{heading}<ul>{links}</ul>{button}</section>')
        elif kind == 'mobile_cta':
            if button and not sticky_button and visible(b, 'mobile'):
                sections.append(f'<aside class="mobile_cta"{block_attr}>{button}</aside>')
                sticky_button = True
        elif kind == 'quote':
            sections.append(f'{prefix}><figure><blockquote>{paragraph}</blockquote><figcaption>{title}</figcaption></figure>{button}</section>')
        elif kind == 'glossary':
            rows = ''.join(f'<dt>{term}</dt><dd>{definition}</dd>' for term, definition in terms)
            sections.append(f'{prefix}>{heading}<dl>{rows}</dl></section>')
        elif kind == 'checklist':
            rows = ''.join(f'<li>{escape(item.strip())}</li>' for item in b['body'].splitlines() if item.strip())
            sections.append(f'{prefix}>{heading}<ul>{rows}</ul></section>')
        elif kind == 'timeline':
            rows = ''.join(f'<li><strong>{date}</strong><p>{event}</p></li>' for date, event in terms)
            sections.append(f'{prefix}>{heading}<ol>{rows}</ol></section>')
        elif kind == 'comparison':
            rows = []
            for line in b['body'].splitlines():
                cells = [escape(cell.strip()) for cell in line.split('|')]
                if len(cells) == 3:
                    label, left, right = cells
                    rows.append(f'<tr><th scope="row">{label}</th><td>{left}</td><td>{right}</td></tr>')
            sections.append(f'{prefix}>{heading}<table><thead><tr><th scope="col">Критерий</th>'
                            f'<th scope="col">Вариант A</th><th scope="col">Вариант B</th></tr></thead>'
                            f'<tbody>{"".join(rows)}</tbody></table></section>')
        elif kind == 'contact':
            sections.append(f'{prefix}>{heading}<address>{paragraph}{button}</address></section>')
        elif kind == 'footer':
            sections.append(f'<footer{block_attr}><div class="wrap"><strong>{title}</strong>{paragraph}{button}</div></footer>')
        elif kind == 'divider':
            sections.append(f'<hr class="wrap"{block_attr}>')
        elif kind in {'image', 'video'}:
            if media or body:
                sections.append(f'{prefix}>{heading}{media}{paragraph}{button}</section>')
        else:
            sections.append(f'{prefix}>{heading}{media}{paragraph}{button}</section>')
    base = canonical(project)
    alternates = ''
    if base and locales:
        options = locales + [(locales[0][0], 'x-default')]
        for locale_slug, code in options:
            alt_url = base + (locale_slug + '.html' if locale_slug else '')
            alternates += f'<link rel="alternate" hreflang="{escape(code)}" href="{escape(alt_url)}">'
    if base and slug:
        base += slug + '.html'
    canonical_tag = f'<link rel="canonical" href="{escape(base)}">' if base else ''
    root = canonical(project)
    social_title = escape(page.get('social_title') or page['title'])
    social_description = escape(page.get('social_description') or page['description'])
    social = (f'<meta property="og:title" content="{social_title}">'
              f'<meta property="og:description" content="{social_description}">'
              f'<meta name="twitter:title" content="{social_title}">'
              f'<meta name="twitter:description" content="{social_description}">')
    image = asset_path(page.get('social_image', ''), directory)
    if image:
        assets.add(image)
    if base:
        social += f'<meta property="og:url" content="{escape(base)}">'
    if image and root and not preview:
        image_url = escape(root + 'assets/' + image.name)
        image_alt = escape(page.get('social_alt') or page['title'])
        social += (f'<meta property="og:image" content="{image_url}">'
                   f'<meta property="og:image:alt" content="{image_alt}">'
                   f'<meta name="twitter:image" content="{image_url}">'
                   f'<meta name="twitter:image:alt" content="{image_alt}">'
                   '<meta name="twitter:card" content="summary_large_image">')
    else:
        social += '<meta name="twitter:card" content="summary">'
    favicon_tag = ''
    favicon = asset_path(project.get('favicon', ''), directory)
    if favicon:
        assets.add(favicon)
        icon_url = ('/assets/' if preview else 'assets/') + favicon.name
        favicon_tag = f'<link rel="icon" type="image/png" href="{icon_url}">'
    robots = '<meta name="robots" content="noindex">' if preview or not base else ''
    css_path = '/site.css' if preview else 'site.css'
    rtl = page['lang'].lower().split('-')[0] in {'ar', 'fa', 'he', 'ur', 'ps', 'dv', 'yi', 'sd', 'ug'}
    direction = ' dir="rtl"' if rtl else ''
    motion = ' motion' if project['motion'] else ''
    html = f"""<!doctype html>
<html lang="{escape(page['lang'])}"{direction}><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(page['title'])}</title>
<meta name="description" content="{escape(page['description'])}">
{social}{favicon_tag}
{robots}{canonical_tag}{alternates}<link rel="stylesheet" href="{css_path}">
<style>:root{{--accent:{project['accent']};--bg:{project['background']}}}{styles(page['blocks'])}</style>
</head><body class="site{motion}{" has-mobile-cta" if sticky_button else ""}">{''.join(sections)}</body></html>"""
    return html, assets

def canonical(project):
    value = external(project['base'])
    if not value:
        return ''
    parsed = urlsplit(value)
    if parsed.path not in ('', '/') or parsed.query or parsed.fragment:
        return ''
    return value.rstrip('/') + '/'

def audit(project, directory, slug=''):
    page = page_data(project, slug)
    extra_media = [page.get('social_image'), project.get('favicon')]
    return [
        ('SEO-заголовок (рекомендуется 1–60 символов)', 0 < len(page['title'].strip()) <= 60),
        ('Описание (рекомендуется 1–160 символов)', 0 < len(page['description'].strip()) <= 160),
        ('Один непустой H1', len([b for b in page['blocks'] if b['kind'] == 'hero']) == 1 and
         any(b['kind'] == 'hero' and b['title'].strip() for b in page['blocks'])),
        ('Canonical и sitemap: указан адрес сайта', bool(canonical(project))),
        ('Все указанные медиа доступны', all(not b['image'] or asset_path(b['image'], directory)
                                               for b in page['blocks']) and all(not name or asset_path(name, directory) for name in extra_media)),
        ('Заполнен alt у изображений', all(not b['image'] or b['image'].endswith('.mp4') or b['alt'].strip()
                                            for b in page['blocks'])),
        ('Язык документа указан', bool(LANG.fullmatch(page['lang']))),
    ]

def mobile_audit(project, directory, slug=''):
    page = page_data(project, slug)
    blocks = [block for block in page['blocks'] if visible(block, 'mobile')]
    heroes = [block for block in blocks if block['kind'] == 'hero']
    images = [block for block in blocks if block['image'] and not block['image'].endswith('.mp4')]
    media = {path for block in page['blocks'] if block['image'] and (path := asset_path(block['image'], directory))}
    missing = any(block['image'] and not asset_path(block['image'], directory) for block in blocks)
    report = [
        ('Один видимый непустой H1 на смартфоне', len(heroes) == 1 and bool(heroes[0]['title'].strip())),
        ('Видимые изображения имеют alt', all(block['alt'].strip() for block in images)),
        ('Мобильные медиа доступны', not missing),
        ('Общий вес медиа страницы до 2 МБ', sum(path.stat().st_size for path in media) <= 2_000_000),
        ('Страница содержит видимые блоки', bool(blocks)),
    ]
    return report

def site_files(project, directory):
    pages = [('', 'index.html')] + [(p['slug'], p['slug'] + '.html') for p in project.get('pages', [])]
    files = {'site.css': WEB / 'site.css'}
    for slug, filename in pages:
        html, assets = render(project, directory, slug=slug)
        files[filename] = html.encode()
        for path in sorted(assets):
            files['assets/' + path.name] = path
    base = canonical(project)
    if base:
        files['robots.txt'] = f'User-agent: *\nAllow: /\nSitemap: {base}sitemap.xml\n'.encode()
        urls = []
        has_locales = False
        for slug, filename in pages:
            location = base + (filename if slug else '')
            variants = translations(project, slug)
            alternatives = ''
            if variants:
                has_locales = True
                for locale_slug, code in variants + [(variants[0][0], 'x-default')]:
                    href = base + (locale_slug + '.html' if locale_slug else '')
                    alternatives += f'<xhtml:link rel="alternate" hreflang="{escape(code)}" href="{escape(href)}"/>'
            urls.append(f'<url><loc>{escape(location)}</loc>{alternatives}</url>')
        namespace = ' xmlns:xhtml="http://www.w3.org/1999/xhtml"' if has_locales else ''
        files['sitemap.xml'] = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                                f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"{namespace}>'
                                f'{"".join(urls)}</urlset>').encode()
    else:
        files['robots.txt'] = b'User-agent: *\nDisallow: /\n'
    return files

def export(project, directory):
    result = BytesIO()
    with ZipFile(result, 'w', ZIP_DEFLATED) as archive:
        for name, value in site_files(project, directory).items():
            if isinstance(value, Path):
                archive.write(value, name)
            else:
                archive.writestr(name, value)
    return result.getvalue()
