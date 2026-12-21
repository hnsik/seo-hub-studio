"""Compare a local draft against public HTML and keep comparable snapshots."""
from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
import json
from time import monotonic

import competitor_evidence as evidence
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

import content_gap
from importer import Document, fetch_html, source_language
from keywords import STOP, tokens
from render import canonical, external, page_data, render

class Scan(Document):
    def __init__(self, address=""):
        super().__init__()
        self.canonical = ''
        self.viewport = False
        self.robots = ''
        self.link_count = 0
        self.image_count = 0
        self.no_alt = 0
        self.address = address
        self.origin = urlsplit(address)
        self.paths = set()
        self.fragments = set()
        self.languages = set()
        self.technology = set()
        self.structure = Counter()
        self.structured = False
        self.elements = sha256()
        self.design = sha256()
        self.in_style = False
        self.counts = Counter()
        self.references = {'internal': {}, 'external': {}}
        self.media = []
        self.alternate_urls = {}
        self.blocks = Counter()
        self.block_order = []
        self.scripts = 0

    def handle_data(self, data):
        super().handle_data(data)
        if self.in_style:
            self.design.update(data.strip().encode())

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == 'style':
            self.in_style = False
        if not self.hidden:
            self.elements.update(f'</{tag}>'.encode())

    def destination(self, href):
        try:
            target = urlsplit(urljoin(self.address, href))
        except ValueError:
            return
        path = evidence.public_path(self.address, href)
        if not path:
            return
        kind = 'internal' if target.hostname == self.origin.hostname else 'external'
        self.counts[kind] += 1
        if len(self.references[kind]) < 100:
            self.references[kind][path] = True
        if kind == 'external':
            return
        if target.path == self.origin.path and target.query == self.origin.query:
            if target.fragment:
                self.fragments.add(target.fragment)
        elif target.path != self.origin.path:
            self.paths.add(target.path)

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        data = dict(attrs)
        if tag == 'style':
            self.in_style = True
        if tag == 'script' and (data.get('type') or '').strip().lower() not in ('application/ld+json', 'application/json'):
            self.scripts += 1
        if not self.hidden and tag in ('header','nav','main','section','article','aside','h1','h2','details',
                                      'footer','table','figure','ul','ol','button','blockquote'):
            self.blocks[tag] += 1
            if len(self.block_order) < 50:
                self.block_order.append(tag)
        if not self.hidden:
            self.elements.update(f'<{tag}>'.encode())
        if data.get('class') or data.get('style'):
            self.design.update(json.dumps([tag, data.get('class'), data.get('style')]).encode())
        if tag == 'link' and 'stylesheet' in (data.get('rel') or '').lower().split():
            self.design.update((data.get('href') or '').encode())
        if tag == 'script' and (data.get('type') or '').strip().lower() == 'application/ld+json':
            self.structured = True
        if tag == 'link' and data.get('href') and 'alternate' in (data.get('rel') or '').lower().split():
            language = (data.get('hreflang') or '').strip().lower()
            if language and len(language) <= 35 and language.replace('-', '').isalnum():
                self.languages.add(language)
                if len(self.alternate_urls) < 50:
                    self.alternate_urls[language] = evidence.public_path(self.address, data['href'])
        if tag in ('link', 'script', 'img'):
            path = data.get('src') or data.get('href') or ''
            if '/wp-content/' in path:
                self.technology.add('WordPress')
            if '/_next/' in path:
                self.technology.add('Next.js')
        if tag == 'link' and 'canonical' in (data.get('rel') or '').lower().split() and not self.canonical:
            self.canonical = (data.get('href') or '')[:2000]
        if tag == 'meta':
            name = (data.get('name') or '').lower()
            if name == 'viewport':
                self.viewport = bool(data.get('content'))
            elif name == 'robots':
                self.robots = (data.get('content') or '')[:200]
        if not self.hidden:
            if tag in ('h1', 'h2', 'nav', 'details', 'table'):
                self.structure[tag] += 1
            if tag == 'a' and data.get('href'):
                self.link_count += 1
                self.destination(data['href'])
            elif tag == 'img':
                self.image_count += 1
                if len(self.media) < 50:
                    self.media.append(dict(src=evidence.public_path(self.address, data.get('src')),
                                           alt=(data.get('alt') or '')[:240] if 'alt' in data else None))
                self.no_alt += int('alt' not in data)

def parse_html(html, address):
    scan = Scan(address)
    scan.feed(html)
    scan.close()
    scan.finish()
    words = [word for tag, text in scan.rows for word in tokens(text)]
    candidates = Counter(word for word in words if word not in STOP and len(word) >= 4 and not word.isdigit())
    try:
        canonical = urljoin(address, scan.canonical) if scan.canonical else ''
    except ValueError:
        canonical = ''
    headings = [{'level': tag, 'text': value[:240]} for tag, value in scan.rows if tag.startswith('h')]
    return scan, {
        'address': address, 'title': scan.title.strip()[:240], 'description': scan.description,
        'canonical': canonical if external(canonical) else '', 'viewport': scan.viewport, 'robots': scan.robots,
        'headings': headings[:40], 'headings_total': len(headings), 'words': len(words),
        'links': scan.link_count, 'images': scan.image_count, 'missing_alt': scan.no_alt,
        'internal': scan.counts['internal'], 'external': scan.counts['external'],
        'internal_urls': list(scan.references['internal']), 'external_urls': list(scan.references['external']),
        'alternate_urls': scan.alternate_urls, 'media': scan.media,
        'structure': scan.elements.hexdigest(), 'design': scan.design.hexdigest(),
        'fingerprint': sha256(' '.join(words).encode()).hexdigest(),
        'terms': dict(candidates.most_common(200)),
        'language': scan.lang, 'alternates': ', '.join(sorted(scan.languages)),
        'technology': ', '.join(sorted(scan.technology)), 'structured': scan.structured,
        'blocks': dict(scan.blocks), 'block_order': scan.block_order, 'scripts': scan.scripts,
        'paths': len(scan.paths), 'fragments': len(scan.fragments),
        **{tag: scan.structure[tag] for tag in ('h1', 'h2', 'nav', 'details', 'table')},
    }

def summarize(html, address):
    return parse_html(html, address)[1]


def create_tables(db):
    import competitor_paths
    competitor_paths.create_tables(db)
    db.execute('''CREATE TABLE IF NOT EXISTS competitor_snapshots(
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL, requested TEXT NOT NULL,
        created TEXT NOT NULL, payload TEXT NOT NULL
    )''')
    db.execute('''CREATE INDEX IF NOT EXISTS competitor_by_project ON competitor_snapshots
                  (project_id,requested,created DESC)''')

    db.execute('''CREATE TABLE IF NOT EXISTS competitor_images(snapshot TEXT PRIMARY KEY, png BLOB NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS competitor_failures(
        project TEXT NOT NULL, requested TEXT NOT NULL, created TEXT NOT NULL, status INTEGER)''')
    db.execute('CREATE INDEX IF NOT EXISTS competitor_failures_recent ON competitor_failures(project,created)')


def search(db, project_id, address):
    if not isinstance(address, str) or len(address) > 2000:
        raise ValueError('Некорректный URL для поиска снимков.')
    return [dict(json.loads(row['payload']), created=row['created'], snapshot=row['id']) for row in db.execute(
        '''SELECT id,payload,created FROM competitor_snapshots WHERE project_id=? AND requested=?
           ORDER BY created DESC, rowid DESC LIMIT 5''', (project_id, address))]

def export_plan(db, project, snapshot):
    if not isinstance(snapshot, str):
        raise ValueError('Выберите сохранённый снимок.')
    row = db.execute('SELECT payload,created FROM competitor_snapshots WHERE project_id=? AND id=?',
                     (project, snapshot)).fetchone()
    if not row:
        raise KeyError('Снимок не найден.')
    report = json.loads(row['payload'])
    if report.get('coverage', {}).get('status') != 'ok':
        raise ValueError('Для этого снимка контент-план недоступен.')
    return content_gap.plan_csv(dict(report, created=row['created']))


def capture(project, directory, raw, file=None, *, observation=None):
    address, slug = raw.get('url'), raw.get('page', '')
    if not isinstance(address, str) or len(address) > 2000 or not isinstance(slug, str):
        raise ValueError('Укажите публичный адрес страницы.')
    address = address.strip()
    if not external(address):
        raise ValueError('Введите публичный HTTP(S)-адрес.')
    ours, _ = render(project, directory, slug=slug)
    if type(raw.get('width', 0)) is not int or raw.get('width', 0) not in (0, 390, 768, 1366):
        raise ValueError('Выберите ширину снимка.')
    if file is None:
        if observation is None:
            observation = {}
        start = monotonic()
        html, final_url = fetch_html(address, observation=observation)
        elapsed = round((monotonic() - start) * 1000)
    else:
        try:
            html = file.decode('utf-8-sig')
        except UnicodeDecodeError as exc:
            raise ValueError('Сохраните HTML в кодировке UTF-8.') from exc
        final_url = address
    local_page = page_data(project, slug)
    public_doc, public = parse_html(html, final_url)
    public['sections'] = evidence.sections(public_doc.rows)
    if not public_doc.rows and not public_doc.title.strip():
        raise ValueError('В HTML отсутствует распознаваемое содержимое.')
    name = (slug or 'index') + '.html'
    local_doc, local = parse_html(ours, urljoin(canonical(project), name))
    language = source_language(public_doc.lang or public_doc.meta_language or public_doc.locale)
    coverage = content_gap.compare(content_gap.outline(public_doc.rows), content_gap.outline(local_doc.rows),
                                   language, local_page['lang'])
    gap = [{'term': term, 'count': count} for term, count in public['terms'].items()
           if count >= 2 and term not in local['terms']]
    report = dict(public=public, local=local, missing_terms=gap[:20], coverage=coverage,
                  input='url' if file is None else 'html', page=name, revision=project['revision'])
    if file is None:
        public.update(status=observation.get('status'), headers_ms=observation.get('headers_ms'),
                      download_ms=elapsed, x_robots=observation.get('robots', ''))
        if raw.get('site_files') is True:
            public.update(evidence.site_files(final_url))
        if raw.get('rdap') is True:
            public.update(evidence.registration(final_url))
    if raw.get('width'):
        origin = final_url if file is None and raw.get('styles') is True else ''
        report['image'], report['_png'] = evidence.capture_image(html, raw['width'], stylesheet_origin=origin)
    return address, report

TRACKED = {
    'title': 'Title', 'description': 'Description', 'canonical': 'Canonical', 'robots': 'Robots',
    'viewport': 'Viewport', 'headings': 'Заголовки', 'fingerprint': 'Текст', 'images': 'Изображения',
    'media': 'Источники изображений и ALT', 'structure': 'Структура', 'design': 'Оформление HTML и CSS',
    'address': 'Конечный адрес', 'internal_urls': 'Внутренние ссылки', 'external_urls': 'Внешние ссылки',
    'alternate_urls': 'Hreflang', 'structured': 'JSON-LD', 'technology': 'Технологии',
    'robots_file': 'robots.txt', 'sitemap': 'sitemap.xml', 'x_robots': 'X-Robots-Tag',
}


def changes(old, current):
    labels = [label for key, label in TRACKED.items() if key in old and key in current and old[key] != current[key]]
    if 'Текст' not in labels and evidence.section_changes(old, current):
        labels.append('Текст')
    return labels


def store_snapshot(db, project_id, address, report):
    previous = db.execute('''SELECT payload FROM competitor_snapshots WHERE project_id=? AND requested=?
        AND COALESCE(json_extract(payload,'$.input'),'url')=? ORDER BY created DESC, rowid DESC LIMIT 1''',
        (project_id, address, report.get('input', 'url'))).fetchone()
    report = dict(report)
    png = report.pop('_png', None)
    public = report['public']
    if public.get('address') and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='backlink_reports'").fetchone():
        report['public'] = dict(public, **evidence.link_evidence(db, project_id, public['address']))
    changed = changes(json.loads(previous['payload'])['public'], public) if previous else []
    created = datetime.now(UTC).isoformat()
    result = dict(report, changed=changed, has_previous=bool(previous))
    snapshot = uuid4().hex
    db.execute('INSERT INTO competitor_snapshots VALUES (?,?,?,?,?)',
               (snapshot, project_id, address, created, json.dumps(result, ensure_ascii=False)))
    db.execute('''DELETE FROM competitor_snapshots WHERE project_id=? AND id NOT IN (
                  SELECT id FROM competitor_snapshots WHERE project_id=?
                  ORDER BY created DESC, rowid DESC LIMIT 100)''', (project_id, project_id))
    db.execute('''DELETE FROM competitor_path_checks WHERE project=? AND
               (older NOT IN (SELECT id FROM competitor_snapshots WHERE project_id=?)
                OR newer NOT IN (SELECT id FROM competitor_snapshots WHERE project_id=?))''',
               (project_id, project_id, project_id))
    if png:
        db.execute('INSERT INTO competitor_images VALUES (?,?)', (snapshot, png))
    db.execute('DELETE FROM competitor_images WHERE snapshot NOT IN (SELECT id FROM competitor_snapshots)')
    return dict(result, created=created, snapshot=snapshot)


def reference_summary(db, project_id):
    snapshots = db.execute('''SELECT requested, created, payload FROM competitor_snapshots
                              WHERE project_id=? ORDER BY created DESC, rowid DESC LIMIT 100''', (project_id,))
    seen = set()
    rows = []
    for snapshot in snapshots:
        report = json.loads(snapshot['payload'])
        key = snapshot['requested'], report.get('input', 'url')
        if key in seen:
            continue
        seen.add(key)
        public = report['public']
        fields = ('address', 'title', 'language', 'alternates', 'h1', 'h2', 'nav', 'details', 'table',
                  'paths', 'fragments', 'words', 'images', 'missing_alt', 'viewport', 'structured', 'technology')
        row = {field: public.get(field) for field in fields}
        for field in ('canonical', 'description'):
            row[field] = bool(public[field]) if field in public else None
        rows.append(dict(row, requested=key[0], source=key[1], created=snapshot['created']))
    return rows


def record_failure(db, project, address, status):
    db.execute('INSERT INTO competitor_failures VALUES (?,?,?,?)',
               (project, address, datetime.now(UTC).isoformat(), status))
    db.execute('''DELETE FROM competitor_failures WHERE rowid IN (
                  SELECT rowid FROM competitor_failures WHERE project=? ORDER BY created DESC,rowid DESC
                  LIMIT -1 OFFSET 100)''', (project,))


def timeline(db, project, address):
    if not isinstance(address, str) or not external(address) or len(address) > 2000:
        raise ValueError('Укажите URL для просмотра истории.')
    rows = db.execute('''SELECT id,created,COALESCE(json_extract(payload,'$.input'),'url') AS input,
        json_extract(payload,'$.public.status') AS status,json_extract(payload,'$.public.title') AS title
        FROM competitor_snapshots WHERE project_id=? AND requested=? ORDER BY created DESC,rowid DESC''',
        (project, address))
    items = [dict(row) for row in rows]
    items.extend(dict(row, id=None, input='url') for row in db.execute(
        'SELECT created,status FROM competitor_failures WHERE project=? AND requested=? ORDER BY rowid DESC',
        (project, address)))
    return sorted(items, key=lambda row: row['created'], reverse=True)


def detail(db, project, snapshot):
    if not isinstance(snapshot, str):
        raise ValueError('Выберите снимок.')
    row = db.execute('SELECT payload,created,requested FROM competitor_snapshots WHERE project_id=? AND id=?',
                     (project, snapshot)).fetchone()
    if not row:
        raise KeyError('Снимок не найден или вышел за пределы истории.')
    return dict(json.loads(row['payload']), created=row['created'], snapshot=snapshot, requested=row['requested'])


def compare(db, project, first, second):
    if first == second or not all(isinstance(key, str) for key in (first, second)):
        raise ValueError('Выберите два разных снимка.')
    pair = [detail(db, project, row['id']) for row in db.execute(
        'SELECT id FROM competitor_snapshots WHERE project_id=? AND id IN (?,?) ORDER BY created,rowid',
        (project, first, second))]
    if len(pair) != 2:
        raise KeyError('Снимок не найден.')
    if len({(item['requested'], item.get('input', 'url')) for item in pair}) != 1:
        raise ValueError('Выберите один URL и один тип источника.')
    old, current = (item['public'] for item in pair)
    pages = None
    if (all(item.get('sitemap', {}).get('complete') for item in (old, current))
            and urlsplit(old['address']).netloc == urlsplit(current['address']).netloc
            and urlsplit(old['address']).scheme == urlsplit(current['address']).scheme):
        a, b = (set(item['sitemap']['paths']) for item in (old, current))
        pages = dict(added=sorted(b - a), removed=sorted(a - b))
    return dict(before=pair[0], after=pair[1], changed=changes(old, current), pages=pages,
                sections=evidence.section_changes(old, current), pixels=evidence.difference(db, project, pair))
