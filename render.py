from datetime import date
from html import escape
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from zipfile import ZipFile, ZIP_DEFLATED
from io import BytesIO

from block_catalog import IMAGE_LIST_TYPES, FIXED_ORDER_TYPES, HERO_TYPES, VARIANTS, shared_container_depth
from animations import watches_viewport
from backgrounds import background_assets, background_motion, layer_css
from block_markup import code_fragment, html_frame, rich_text, semantic_markup, semantic_table, style_tag, table_rows
from page_code import css_error
from demo import demo_enabled, demo_markup
from icons import svg_icon
from favicons import icon_links, site_icons
from site_fonts import FONT_FILE, font_names, font_notices, font_styles
from logos import HEADER_TYPES, logo_markup
from responsive import DEVICES, QUERIES, container_styles, styles, theme_styles, visible

WEB = Path(__file__).resolve().parent / 'web'
HEX = re.compile(r'#[0-9a-fA-F]{6}\Z')
SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*\Z')
LANG = re.compile(r'[a-z]{2,3}(?:-[A-Za-z]{4}-(?:[A-Za-z]{2}|[0-9]{3})|-[A-Za-z0-9]{2,8})?\Z')
ASSET = re.compile(r'(?:[a-f0-9]{64}|crash|avia|pickaxe)\.(?:webp|png|jpg|avif|mp4|svg)\Z')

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
    if not (ASSET.fullmatch(name) or FONT_FILE.fullmatch(name)):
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

def indexable(page):
    return not page.get('noindex') and page.get('slug') != '404'


def indexable_translations(project, slug, locales):
    if not indexable(page_data(project, slug)):
        return []
    options = [(locale, code) for locale, code in locales if indexable(page_data(project, locale))]
    return options + [(options[0][0], 'x-default')] if len(options) > 1 else []


def structured_page(project, page, root, address):
    site_id = root + '#website'
    site = {'@type': 'WebSite', '@id': site_id, 'url': root, 'name': project['name']}
    document = {'@type': 'WebPage', '@id': address + '#webpage', 'url': address,
                'name': page['title'] or page['name'], 'inLanguage': page['lang'],
                'isPartOf': {'@id': site_id}}
    if page['description'].strip():
        document['description'] = page['description']
    payload = json.dumps({'@context': 'https://schema.org', '@graph': [site, document]}, ensure_ascii=False)
    return '<script type="application/ld+json">' + payload.replace('<', r'\u003c') + '</script>'


def all_blocks(project):
    yield from project['blocks']
    for page in project.get('pages', []):
        yield from page['blocks']

def adaptive_images(block):
    return {device: block.get('layout', {}).get(device, {}).get('image', '') for device in DEVICES}


def block_images(block):
    if block['kind'] in IMAGE_LIST_TYPES:
        images = [(name.strip(), alt.strip()) for name, alt in pairs(block['body'])
                  if ASSET.fullmatch(name.strip()) and not name.strip().endswith('.mp4')]
        yield from (images[:2] if block['kind'] == 'image_comparison' else images)
    else:
        if block['image']:
            yield block['image'], block['alt']
        if block.get('mobile_video'):
            yield block['mobile_video'], block['alt']
        for name in adaptive_images(block).values():
            if name:
                yield name, block['alt']


def media_names(project):
    names = {name for block in all_blocks(project) for name in block_media_names(block)}
    names.update(page['social_image'] for page in [project, *project.get('pages', [])] if page.get('social_image'))
    if project.get('favicon'):
        names.add(project['favicon'])
    names.update(project.get('favicon_sizes', {}).values())
    if project.get('logo', {}).get('asset'):
        names.add(project['logo']['asset'])
    return names


def project_assets(project):
    return media_names(project) | font_names(project)


def page_logo_asset(project, page, device=None):
    if any(block['kind'] in HEADER_TYPES and (device is None or visible(block, device)) for block in page['blocks']):
        return project.get('logo', {}).get('asset', '')
    return ''


def block_media_names(block):
    yield from (name for name, _ in block_images(block))
    yield from background_assets(block)


def needs_motion_script(block):
    return watches_viewport(block) or background_motion(block)


def render_background(block, asset_prefix, directory, assets, motion):
    layers = []
    rules = []
    root = f'[data-block="{block["id"]}"]'
    for device, query in QUERIES.items():
        profile = block.get('layout', {}).get(device, {})
        if not profile.get('background'):
            continue
        active = motion and not profile.get('calm')
        css = [f'{root}{{position:relative;isolation:isolate}}', f'{root}>.studio-background{{display:block}}']
        moving = []
        for index, layer in enumerate(profile['background']):
            url = ''
            if layer.get('asset') and (path := asset_path(layer['asset'], directory)):
                assets.add(path)
                url = asset_prefix + path.name
            attribute = ''
            selector = f'{root}>.studio-background>[data-bg-device="{device}"][data-bg-layer="{index}"]'
            css.append(f'{selector}{{display:block;{layer_css(layer, url)}}}')
            if active and layer['movement'] != 'still':
                depth = layer['depth']
                movement = 'translate:0 var(--studio-parallax,0px);'
                if layer['movement'] == 'parallax':
                    attribute = f' data-bg-parallax="{depth}"'
                else:
                    movement = (f'--studio-bg-depth:{depth}px;animation:studio-bg-drift {layer["duration"]}ms '
                                'ease-in-out infinite;')
                moving.append(f'{selector}{{inset:-{depth}px;{movement}}}')
            video = ''
            if active and layer['kind'] == 'video' and url:
                video = (f'<video class="studio-bg-video" data-bg-video="{url}" loop muted playsinline '
                         'preload="none"></video>')
                css.append(f'{selector}>.studio-bg-video{{object-fit:{layer["fit"]};object-position:{layer["position"]}}}')
            layers.append(f'<span class="studio-bg-layer" data-bg-device="{device}" data-bg-layer="{index}"'
                          f'{attribute}>{video}</span>')
        if moving:
            css.append(f'@media (prefers-reduced-motion:no-preference){{{"".join(moving)}}}')
        rules.append(f'@media {query}{{{"".join(css)}}}')
    markup = f'<span class="studio-background" aria-hidden="true">{"".join(layers)}</span>' if layers else ''
    return markup, ''.join(rules)

def uses_responsive_order(page):
    return any(block['kind'] not in FIXED_ORDER_TYPES and
               any('order' in entry for entry in block.get('layout', {}).values())
               for block in page['blocks'])


def mobile_cta_scroll(block):
    return block.get('layout', {}).get('mobile', {}).get('bar_scroll', 0)


def has_block_anchor(block):
    return block['kind'] in {'text', 'rich_text'} and bool(block['title'] or block['body'])


def render(project, directory, preview=False, slug='', version=None, edit_channel='', icon_files=None, code_override=None,
           preview_resources='/', public_root=None):
    page = page_data(project, slug)
    page_code = page.get('page_code', {}) if code_override is None else code_override
    extra = project.get('pages', [])
    locales = translations(project, slug)
    version_query = f'&version={version}' if version is not None else ''
    is_error_page = slug == '404'
    file_prefix = '/' if is_error_page else ''
    resource_prefix = preview_resources if preview else file_prefix
    asset_prefix = resource_prefix + 'assets/'
    editable = preview and bool(edit_channel)
    title_field = ' data-preview-field="title" tabindex="0"' if editable else ''
    body_field = ' data-preview-field="body" tabindex="0"' if editable else ''
    home = '/' if is_error_page else 'index.html'
    page_links = {'index.html': '?page=' + version_query if preview else home}
    for item in extra:
        name = item['slug'] + '.html'
        page_links[name] = '?page=' + item['slug'] + version_query if preview else file_prefix + name

    assets = set()
    branding = project.get('logo', {})
    logo_url = ''
    if logo_file := asset_path(page_logo_asset(project, page), directory):
        assets.add(logo_file)
        logo_url = asset_prefix + logo_file.name
    logo = logo_markup(branding, logo_url, project['name'])
    sections = []
    anchor = False
    top_anchor = False
    available_anchors = {'#top'} if any(b['kind'] in HERO_TYPES for b in page['blocks']) else set()
    if any(b['kind'] == 'text' for b in page['blocks']):
        available_anchors.add('#about')

    headings = [(f'block-{block["id"]}', block['title']) for block in page['blocks']
                if block['title'] and block['kind'] in {'text', 'rich_text'}]
    available_anchors.update('#block-' + block['id'] for block in page['blocks'] if has_block_anchor(block))

    def page_link(value):
        if value.startswith('#') and value not in available_anchors:
            return ''
        return page_links.get(value) or link(value)
    def language_menu():
        links = []
        for locale_slug, code in locales:
            ref = (locale_slug or 'index') + '.html'
            current = ' aria-current="page"' if locale_slug == slug else ''
            links.append(f'<a href="{escape(page_links[ref])}" lang="{escape(code)}"{current}>{escape(code)}</a>')
        return '<nav class="language-links" aria-label="Languages">' + ''.join(links) + '</nav>' if links else ''

    sticky_button = False
    sticky_scroll = 0
    sticky_header = False
    responsive_order = uses_responsive_order(page)
    responsive_video = False
    viewport_motion = project['motion'] and any(needs_motion_script(block) for block in page['blocks'])
    background_rules = []
    previous_path = []
    for index, b in enumerate(page['blocks'], start=1):
        path = b.get('containers', [])
        shared = shared_container_depth(previous_path, path)
        sections.append('</div>' * (len(previous_path) - shared))
        sections.extend(f'<div data-container="{escape(ident)}">' for ident in path[shared:])
        previous_path = path
        before = len(sections)
        variant = VARIANTS.get(b['kind'])
        kind = variant.renderer if variant else b['kind']
        variant_class = f' {b["kind"]}' if variant and kind != b['kind'] else ''
        title, body = escape(b['title']), escape(b['body'])
        path = asset_path(b['image'], directory)
        media = ''
        if kind != 'gallery':
            sources = {device: asset_path(name, directory) for device, name in adaptive_images(b).items() if name}
            fallback = path or next((item for item in reversed(sources.values()) if item), None)
            if fallback and (kind != 'background_video' or fallback.suffix == '.mp4'):
                assets.add(fallback)
                source = asset_prefix + fallback.name
                if fallback.suffix == '.mp4':
                    mute = ' muted' if kind == 'background_video' else ''
                    tag = f'<video controls{mute} playsinline preload="none"'
                    alternate = asset_path(b.get('mobile_video', ''), directory)
                    if alternate:
                        assets.add(alternate)
                        responsive_video = True
                        media = (f'{tag} data-mobile-source><source media="{QUERIES["mobile"]}"'
                                 f' src="{asset_prefix}{alternate.name}" type="video/mp4">'
                                 f'<source src="{source}" type="video/mp4"></video>')
                    else:
                        media = f'{tag} src="{source}"></video>'
                else:
                    loading = 'eager' if kind == 'hero' and not top_anchor else 'lazy'
                    media = f'<img src="{source}" alt="{escape(b["alt"] or b["title"])}" loading="{loading}">'
                    variants = []
                    for device, alternate in sources.items():
                        if alternate:
                            assets.add(alternate)
                            variants.append(f'<source media="{QUERIES[device]}" srcset="{asset_prefix + alternate.name}">')
                    if variants:
                        media = '<picture class="adaptive-picture">' + ''.join(variants) + media + '</picture>'
        href = page_link(b['url'])
        button = f'<a class="cta" href="{escape(href)}">{escape(b["button"])}</a>' if href and b['button'] else ''
        block_attr = f' data-block="{b["id"]}"'
        if viewport_motion and watches_viewport(b):
            block_attr += ' data-motion-watch'
        if editable and kind != 'spacer':
            block_attr += ' tabindex="0"'
        if responsive_order and b['kind'] not in FIXED_ORDER_TYPES:
            block_attr += f' data-content-order="{index}"'
            for device in DEVICES:
                order = b.get('layout', {}).get(device, {}).get('order')
                if order is not None:
                    block_attr += f' data-order-{device}="{order}"'
        prefix = f'<section class="{kind}{variant_class} wrap"{block_attr}'
        block_id = f' id="block-{b["id"]}"' if has_block_anchor(b) else ''
        paragraph_id = ''
        if kind == 'text' and not anchor:
            prefix += ' id="about"'
            anchor = True
            if not title:
                paragraph_id = block_id
        elif not title:
            prefix += block_id
        heading = f'<h2{block_id}{title_field}>{title}</h2>' if title else ''
        paragraph_field = '' if kind == 'date' else body_field
        paragraph = f'<p{paragraph_id}{paragraph_field}>{body}</p>' if body else ''
        terms = [(escape(a), escape(v)) for a, v in pairs(b['body'])]
        if kind == 'header':
            sticky_header |= b['kind'] == 'sticky_header'
            nav = ''.join(f'<a href="{href}">{label}</a>' for href, label in
                          (('#top', 'Главная'), ('#about', 'Обзор')) if href in available_anchors)
            if extra:
                entries = [('index.html', 'Главная')] + [(item['slug'] + '.html', item['name']) for item in extra if not item.get('translation_of')]
                nav = ''.join(f'<a href="{escape(page_links[ref])}">{escape(name)}</a>' for ref, name in entries)
            header_class = f' class="{b["kind"]}"' if variant else ''
            brand = logo or f'<strong{title_field}>{title}</strong>'
            if b.get('tagline'):
                edit = ' data-preview-field="tagline" tabindex="0"' if editable else ''
                brand += f'<small{edit}>{escape(b["tagline"])}</small>'
            if b.get('tagline') or any('brand_size' in profile or 'brand_color' in profile or 'brand_weight' in profile
                                       for profile in b.get('layout', {}).values()):
                brand = f'<span class="header-brand">{brand}</span>'
            auto = ' data-auto-nav' if not extra and any(
                row.get('auto_nav_hidden') for row in b.get('layout', {}).values()) else ''
            sections.append(f'<header{header_class}{block_attr}><div class="wrap">{brand}'
                            f'<nav{auto}>{nav}</nav>{language_menu()}{button}</div></header>')
        elif kind == 'hero':
            overline = ''
            if b.get('overline'):
                edit = ' data-preview-field="overline" tabindex="0"' if editable else ''
                overline = f'<span class="hero-overline"{edit}>{escape(b["overline"])}</span>'
            hero_id = '' if top_anchor else ' id="top"'
            top_anchor = True
            sections.append(f'<section class="hero{variant_class}"{hero_id}{block_attr}>{media}'
                            f'<div class="wrap">{overline}<h1{title_field}>{title}</h1>{paragraph}{button}</div></section>')
        elif kind == 'background_video':
            video_class = ' class="background-video-stage"' if media else ''
            sections.append(f'{prefix}><div{video_class}>{media}'
                            f'<div class="background-copy">{heading}{paragraph}{button}</div></div></section>')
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
                            for label, value in pairs(b['body']) if (url := page_link(value.strip())))
            sections.append(f'{prefix}>{heading}<ul>{links}</ul>{button}</section>')
        elif kind == 'navigation' or kind == 'article_grid':
            links = [(escape(label), escape(url)) for label, value in pairs(b['body'])
                     if (url := page_link(value.strip()))]
            if kind == 'article_grid':
                content = ''.join(f'<article><h3><a href="{escape(url)}">{label}</a></h3></article>'
                                  for label, url in links)
                sections.append(f'{prefix}>{heading}<div class="cards">{content}</div></section>')
            else:
                link_class = ' class="cta"' if b['kind'] == 'button_group' else ''
                entries = ''.join(f'<li><a{link_class} href="{escape(url)}">{label}</a></li>' for label, url in links)
                tag = 'ol' if b['kind'] == 'breadcrumbs' else 'ul'
                sections.append(f'{prefix}>{heading}<nav aria-label="{title}"><{tag}>{entries}</{tag}></nav></section>')
        elif kind == 'language_selector':
            sections.append(f'{prefix}>{heading}{language_menu()}</section>')
        elif kind == 'contents':
            entries = ''.join(f'<li><a href="#{identifier}">{escape(label)}</a></li>' for identifier, label in headings)
            sections.append(f'{prefix}>{heading}<nav aria-label="{title}"><ol>{entries}</ol></nav></section>')
        elif kind == 'gallery':
            images = []
            for name, alt in block_images(b):
                if path := asset_path(name, directory):
                    assets.add(path)
                    source = asset_prefix + path.name
                    caption = f'<figcaption>{escape(alt)}</figcaption>' if b['kind'] == 'image_comparison' and alt else ''
                    images.append(f'<figure><img src="{source}" alt="{escape(alt)}" loading="lazy" decoding="async">'
                                  f'{caption}</figure>')
            sections.append(f'{prefix}>{heading}<div class="image-strip" tabindex="0">{"".join(images)}</div></section>')
        elif kind == 'tabs':
            panels = []
            for index, (label, text) in enumerate(terms):
                checked = ' checked' if index == 0 else ''
                ident = f'tab-{b["id"]}-{index}'
                panels.append(f'<div><input type="radio" id="{ident}" name="tabs-{b["id"]}"{checked}>'
                              f'<label for="{ident}">{label}</label><div class="tab-panel"><p>{text}</p></div></div>')
            sections.append(f'{prefix}>{heading}<div class="tab-list">{"".join(panels)}</div></section>')
        elif kind == 'pros_cons':
            columns = ''.join(f'<li><strong>{label}</strong><p>{text}</p></li>' for label, text in terms)
            sections.append(f'{prefix}>{heading}<ul>{columns}</ul></section>')
        elif kind == 'rich_text':
            sections.append(f'{prefix}>{heading}{rich_text(b["body"])}{button}</section>')
        elif kind in ('custom_html', 'data_table'):
            table = semantic_table(b)
            markup = None
            if table is not None:
                markup = semantic_markup(table)
            elif kind == 'data_table':
                rows = table_rows(b['body'])
                header = ''
                if rows and b['kind'] == 'data_table':
                    cells = ''.join(f'<th scope="col">{escape(value)}</th>' for value in rows.pop(0))
                    header = f'<thead><tr>{cells}</tr></thead>'
                content = [''.join(f'<td>{escape(value)}</td>' for value in row) for row in rows]
                body_rows = ''.join(f'<tr>{row}</tr>' for row in content)
                markup = f'<table>{header}<tbody>{body_rows}</tbody></table>'
            else:
                css = b.get('code', {}).get('css') if 'code' in b else None
                frame = html_frame(b['body'], b['title'], page['lang'], css) if b['body'].strip() else ''
                sections.append(f'{prefix}>{heading}{frame}</section>')
            if markup is not None:
                table_label = title or 'Table'
                sections.append(f'{prefix}>{heading}<div class="table-scroll" tabindex="0" role="region" aria-label="{table_label}">'
                                f'{markup}</div></section>')
        elif kind == 'date':
            stamp = b['body'].strip()
            try:
                formatted = date.fromisoformat(stamp).isoformat()
            except ValueError:
                content = paragraph
            else:
                content = f'<time datetime="{formatted}">{formatted}</time>'
            sections.append(f'{prefix}>{heading}{content}</section>')
        elif kind == 'spacer':
            sections.append(f'{prefix} aria-hidden="true"></section>')
        elif kind == 'card':
            sections.append(f'{prefix}><article>{heading}{media}{paragraph}{button}</article></section>')
        elif kind == 'mobile_cta':
            if button and not sticky_button and visible(b, 'mobile'):
                sticky_scroll = mobile_cta_scroll(b)
                condition = f' data-show-after="{sticky_scroll}"' if sticky_scroll else ''
                hidden = ' cta-await-scroll' if sticky_scroll else ''
                sections.append(f'<aside class="mobile_cta{hidden}"{block_attr}{condition}>'
                                f'<a class="cta" href="{escape(href)}"><span>{escape(b["button"])}</span></a></aside>')
                sticky_button = True
        elif kind == 'quote':
            sections.append(f'{prefix}><figure><blockquote>{paragraph}</blockquote>'
                            f'<figcaption{title_field}>{title}</figcaption></figure>{button}</section>')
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
            sections.append(f'<footer{block_attr}><div class="wrap"><strong{title_field}>{title}</strong>'
                            f'{paragraph}{button}</div></footer>')
        elif kind == 'divider':
            sections.append(f'<hr class="wrap"{block_attr}>')
        elif kind in {'image', 'video'}:
            if media or body:
                sections.append(f'{prefix}>{heading}{media}{paragraph}{button}</section>')
        elif kind == 'demo':
            settings = demo_markup(b, preview, page['lang'])
            sections.append(f'{prefix}>{heading}{media}{paragraph}{button}{settings}</section>')
        elif kind == 'svg_icon':
            sections.append(f'{prefix}>{heading}{svg_icon(b)}{paragraph}{button}</section>')
        else:
            sections.append(f'{prefix}>{heading}{media}{paragraph}{button}</section>')
        if len(sections) > before:
            decoration, css = render_background(b, asset_prefix, directory, assets, project['motion'])
            if decoration:
                sections[-1] = sections[-1].replace('>', '>' + decoration, 1)
                background_rules.append(css)
    sections.append('</div>' * len(previous_path))
    if page_code.get('html'):
        fragment = code_fragment(page_code['html'])['html']
        if fragment:
            sections.append(f'<section class="page-code-fragment wrap">{fragment}</section>')
    base = canonical(project) if public_root is None else public_root
    alternates = ''
    if base:
        for locale_slug, code in indexable_translations(project, slug, locales):
            alt_url = base + (locale_slug + '.html' if locale_slug else '')
            alternates += f'<link rel="alternate" hreflang="{escape(code)}" href="{escape(alt_url)}">'
    root = base
    if base and slug:
        base = '' if is_error_page else base + slug + '.html'
    canonical_tag = f'<link rel="canonical" href="{escape(base)}">' if base else ''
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
                   f'<meta name="twitter:card" content="{page.get("twitter_card") or "summary_large_image"}">')
    else:
        social += '<meta name="twitter:card" content="summary">'
    favicon_tag = ''
    favicon = asset_path(project.get('favicon', ''), directory)
    if favicon:
        assets.add(favicon)
        icon_url = asset_prefix + favicon.name
        favicon_tag = f'<link rel="icon" type="image/png" href="{icon_url}">'
    if not preview:
        icons = icon_files if icon_files is not None else site_icons(project, directory, asset_path)
        favicon_tag += icon_links(icons, resource_prefix)
    allow_index = not preview and bool(base) and indexable(page)
    robots = '' if allow_index else '<meta name="robots" content="noindex">'
    structured = structured_page(project, page, root, base) if allow_index else ''
    css_path = resource_prefix + 'site.css'
    behavior_script = ''
    if responsive_order or sticky_button or sticky_header or responsive_video:
        script_path = resource_prefix + 'site-order.js'
        behavior_script = f'<script defer src="{script_path}"></script>'
    if not preview and any(demo_enabled(block) for block in page['blocks']):
        behavior_script += f'<script defer src="{resource_prefix}site-demo.js"></script>'
    if viewport_motion:
        behavior_script += f'<script defer src="{resource_prefix}site-motion.js"></script>'
    edit_resources = ''
    if editable:
        edit_resources = ('<link rel="stylesheet" href="/preview-edit.css">'
                          f'<script defer src="/preview-edit.js" data-channel="{escape(edit_channel)}"></script>')
    language, *subtags = page['lang'].lower().split('-')
    script = next((part for part in subtags if len(part) == 4 and part.isalpha()), '')
    rtl = (script in {'arab', 'hebr', 'thaa', 'nkoo', 'adlm', 'syrc'} if script else
           language in {'ar', 'fa', 'he', 'ur', 'ps', 'dv', 'yi', 'sd', 'ug'})
    direction = ' dir="rtl"' if rtl else ''
    motion = ' motion' if project['motion'] else ''
    page_styles = (theme_styles(project.get('theme_style', {})) + container_styles(page.get('container_layout', {}))
                   + ''.join(background_rules)
                   + styles(page['blocks'])
                   + font_styles(project.get('custom_fonts', {}), asset_prefix, directory, asset_path, assets))
    user_css = page_code.get('css', '')
    static_styles = style_tag(user_css) if user_css and not css_error(user_css) else ''
    html = f"""<!doctype html>
<html lang="{escape(page['lang'])}"{direction}><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{escape(page['title'])}</title>
<meta name="description" content="{escape(page['description'])}">
{social}{favicon_tag}
{robots}{canonical_tag}{alternates}{structured}<link rel="stylesheet" href="{css_path}">
<style>:root{{--accent:{project['accent']};--bg:{project['background']}}}{page_styles}</style>{static_styles}{behavior_script}{edit_resources}
</head><body class="site{motion}{" has-mobile-cta" if sticky_button else ""}">{''.join(sections)}</body></html>"""
    return html, assets

def github_project_path(parsed):
    path = parsed.path.removesuffix('/')
    if (parsed.scheme != 'https' or not parsed.hostname or not parsed.hostname.endswith('.github.io')
            or not re.fullmatch(r'/[A-Za-z0-9][A-Za-z0-9._-]{0,99}', path)):
        return False
    try:
        return parsed.port in (None, 443)
    except ValueError:
        return False


def canonical(project):
    value = external(project['base'])
    if not value:
        return ''
    parsed = urlsplit(value)
    if (parsed.path not in ('', '/') and not github_project_path(parsed)) or parsed.query or parsed.fragment:
        return ''
    return value.rstrip('/') + '/'

def audit(project, directory, slug=''):
    page = page_data(project, slug)
    extra_media = [page.get('social_image'), project.get('favicon'), page_logo_asset(project, page),
                   *project.get('favicon_sizes', {}).values(), *font_names(project)]
    return [
        ('SEO-заголовок (рекомендуется 1–60 символов)', 0 < len(page['title'].strip()) <= 60),
        ('Описание (рекомендуется 1–160 символов)', 0 < len(page['description'].strip()) <= 160),
        ('Один непустой H1', len([b for b in page['blocks'] if b['kind'] in HERO_TYPES]) == 1 and
         any(b['kind'] in HERO_TYPES and b['title'].strip() for b in page['blocks'])),
        ('Canonical и sitemap: указан адрес сайта', bool(canonical(project))),
        ('Все указанные медиа доступны', all(asset_path(name, directory)
                                               for b in page['blocks'] for name in block_media_names(b))
         and all(not name or asset_path(name, directory) for name in extra_media)),
        ('Заполнен alt у изображений', all(name.endswith('.mp4') or alt.strip()
                                            for b in page['blocks'] for name, alt in block_images(b))),
        ('Язык документа указан', bool(LANG.fullmatch(page['lang']))),
    ]

def mobile_media(block):
    yield from ((name, None) for name in background_assets(block, 'mobile'))
    if block['kind'] in IMAGE_LIST_TYPES:
        yield from block_images(block)
        return
    alternatives = adaptive_images(block)
    name = block.get('mobile_video') or alternatives['mobile'] or block['image'] or next(
        (name for name in reversed(alternatives.values()) if name), '')
    if name:
        yield name, block['alt']


def mobile_audit(project, directory, slug=''):
    page = page_data(project, slug)
    blocks = [block for block in page['blocks'] if visible(block, 'mobile')]
    heroes = [block for block in blocks if block['kind'] in HERO_TYPES]
    images = [(name, alt) for block in blocks for name, alt in mobile_media(block)]
    media = {path for name, _ in images if (path := asset_path(name, directory))}
    missing = any(not asset_path(name, directory) for name, _ in images)
    report = [
        ('Один видимый непустой H1 на смартфоне', len(heroes) == 1 and bool(heroes[0]['title'].strip())),
        ('Видимые изображения имеют alt', all(alt is None or name.endswith('.mp4') or alt.strip() for name, alt in images)),
        ('Мобильные медиа доступны', not missing),
        ('Общий вес медиа страницы до 2 МБ', sum(path.stat().st_size for path in media) <= 2_000_000),
        ('Страница содержит видимые блоки', bool(blocks)),
    ]
    return report

def page_scripts(html):
    for script in ('site-order.js', 'site-demo.js', 'site-motion.js'):
        if any(f'<script defer src="{prefix}{script}">' in html for prefix in ('', '/')):
            yield script


def mobile_performance(project, directory, slug=''):
    page = page_data(project, slug)
    html, _ = render(project, directory, slug=slug)
    files = {'index.html' if not slug else slug + '.html': (len(html.encode()), 'initial'),
             'site.css': ((WEB / 'site.css').stat().st_size, 'initial')}
    for script in page_scripts(html):
        files[script] = ((WEB / script).stat().st_size, 'initial')
    selected = {}
    usages = {}
    selected.update(dict.fromkeys(font_names(project), 'initial'))
    first_hero = next((block for block in page['blocks'] if block['kind'] in HERO_TYPES), None)
    if project.get('favicon'):
        selected[project['favicon']] = 'initial'
    if logo := page_logo_asset(project, page, 'mobile'):
        selected[logo] = 'initial'
    for block in page['blocks']:
        if not visible(block, 'mobile'):
            continue
        for name, alt in mobile_media(block):
            caption = block['title'] or block['kind']
            labels = usages.setdefault(name, [])
            if caption not in labels and len(labels) < 3:
                labels.append(caption)
            group = 'video' if name.endswith('.mp4') else 'initial' if block is first_hero or alt is None else 'deferred'
            if group == 'initial' or name not in selected:
                selected[name] = group
    missing = []
    for name, group in selected.items():
        path = asset_path(name, directory)
        if path:
            files[name] = (path.stat().st_size, group)
        else:
            missing.append(name)
    totals = {group: 0 for group in ('initial', 'deferred', 'video')}
    for size, group in files.values():
        totals[group] += size
    resources = [dict(name=name, bytes=size, group=group, blocks=usages.get(name, [])) for name, (size, group) in files.items()]
    resources.sort(key=lambda item: (-item['bytes'], item['name']))
    return dict(totals=totals, resources=resources[:20], resource_count=len(resources), missing=missing)


def missing_page(project, root='/'):
    is_russian = project['lang'].split('-')[0] == 'ru'
    language = 'ru' if is_russian else 'en'
    heading, link = ('Страница не найдена', 'На главную') if is_russian else ('Page not found', 'Back to the home page')
    return (f'<!doctype html><html lang="{language}"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<meta name="robots" content="noindex">'
            f'<title>404 · {heading} · {escape(project["name"])}</title>'
            f'<style>body{{margin:0;background:{project["background"]};color:#fff;font:1rem system-ui}}'
            'main{box-sizing:border-box;width:min(48rem,calc(100% - 2rem));margin:12vh auto;'
            'padding:1.5rem;background:#191d2b;border-radius:.75rem}a{color:inherit}</style>'
            f'</head><body><main><h1>404 · {heading}</h1><p><a href="{escape(root)}">{link}</a></p></main></body></html>').encode()


def site_files(project, directory, *, public_root=None):
    pages = [('', 'index.html')] + [(p['slug'], p['slug'] + '.html') for p in project.get('pages', [])]
    icons = site_icons(project, directory, asset_path)
    files = {'site.css': WEB / 'site.css', **icons}
    notices = font_notices(project.get('custom_fonts', {}))
    if notices:
        files['FONT-LICENSES.txt'] = notices
    for slug, filename in pages:
        html, assets = render(project, directory, slug=slug, icon_files=icons, public_root=public_root)
        files.update((name, WEB / name) for name in page_scripts(html))
        files[filename] = html.encode()
        for path in sorted(assets):
            files['assets/' + path.name] = path
    base = canonical(project) if public_root is None else public_root
    fallback = base if base and github_project_path(urlsplit(base)) else '/'
    files.setdefault('404.html', missing_page(project, public_root or fallback))
    if base:
        files['robots.txt'] = b'User-agent: *\nAllow: /\n'
        urls = []
        has_locales = False
        for slug, filename in pages:
            if not indexable(page_data(project, slug)):
                continue
            location = base + (filename if slug else '')
            variants = indexable_translations(project, slug, translations(project, slug))
            alternatives = ''
            if variants:
                has_locales = True
                for locale_slug, code in variants:
                    href = base + (locale_slug + '.html' if locale_slug else '')
                    alternatives += f'<xhtml:link rel="alternate" hreflang="{escape(code)}" href="{escape(href)}"/>'
            urls.append(f'<url><loc>{escape(location)}</loc>{alternatives}</url>')
        if urls:
            namespace = ' xmlns:xhtml="http://www.w3.org/1999/xhtml"' if has_locales else ''
            files['sitemap.xml'] = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                                    f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"{namespace}>'
                                    f'{"".join(urls)}</urlset>').encode()
            files['robots.txt'] += f'Sitemap: {base}sitemap.xml\n'.encode()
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
