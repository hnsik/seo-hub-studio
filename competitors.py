"""Compare a local draft against public HTML and keep comparable snapshots."""
from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
import json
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

    def destination(self, href):
        try:
            target = urlsplit(urljoin(self.address, href))
        except ValueError:
            return
        if target.scheme not in ('http', 'https') or target.hostname != self.origin.hostname:
            return
        if target.path == self.origin.path and target.query == self.origin.query:
            if target.fragment:
                self.fragments.add(target.fragment)
        elif target.path != self.origin.path:
            self.paths.add(target.path)

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        data = dict(attrs)
        if tag == 'script' and (data.get('type') or '').strip().lower() == 'application/ld+json':
            self.structured = True
        if tag == 'link' and data.get('href') and 'alternate' in (data.get('rel') or '').lower().split():
            language = (data.get('hreflang') or '').strip().lower()
            if language and len(language) <= 35 and language.replace('-', '').isalnum():
                self.languages.add(language)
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
        'fingerprint': sha256(' '.join(words).encode()).hexdigest(),
        'terms': dict(candidates.most_common(200)),
        'language': scan.lang, 'alternates': ', '.join(sorted(scan.languages)),
        'technology': ', '.join(sorted(scan.technology)), 'structured': scan.structured,
        'paths': len(scan.paths), 'fragments': len(scan.fragments),
        **{tag: scan.structure[tag] for tag in ('h1', 'h2', 'nav', 'details', 'table')},
    }

def summarize(html, address):
    return parse_html(html, address)[1]


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS competitor_snapshots(
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL, requested TEXT NOT NULL,
        created TEXT NOT NULL, payload TEXT NOT NULL
    )''')
    db.execute('''CREATE INDEX IF NOT EXISTS competitor_by_project ON competitor_snapshots
                  (project_id,requested,created DESC)''')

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


def capture(project, directory, raw, file=None):
    address, slug = raw.get('url'), raw.get('page', '')
    if not isinstance(address, str) or len(address) > 2000 or not isinstance(slug, str):
        raise ValueError('Укажите публичный адрес страницы.')
    address = address.strip()
    if not external(address):
        raise ValueError('Введите публичный HTTP(S)-адрес.')
    ours, _ = render(project, directory, slug=slug)
    if file is None:
        html, final_url = fetch_html(address)
    else:
        try:
            html = file.decode('utf-8-sig')
        except UnicodeDecodeError as exc:
            raise ValueError('Сохраните HTML в кодировке UTF-8.') from exc
        final_url = address
    local_page = page_data(project, slug)
    public_doc, public = parse_html(html, final_url)
    if not public_doc.rows and not public_doc.title.strip():
        raise ValueError('В HTML отсутствует распознаваемое содержимое.')
    name = (slug or 'index') + '.html'
    local_doc, local = parse_html(ours, urljoin(canonical(project), name))
    language = source_language(public_doc.lang or public_doc.meta_language or public_doc.locale)
    coverage = content_gap.compare(content_gap.outline(public_doc.rows), content_gap.outline(local_doc.rows),
                                   language, local_page['lang'])
    gap = [{'term': term, 'count': count} for term, count in public['terms'].items()
           if count >= 2 and term not in local['terms']]
    return address, dict(public=public, local=local, missing_terms=gap[:20], coverage=coverage,
                         input='url' if file is None else 'html', page=name, revision=project['revision'])

def store_snapshot(db, project_id, address, report):
    previous = search(db, project_id, address)
    changed = []
    if previous:
        old, current = previous[0]['public'], report['public']
        fields = {'title': 'Title', 'description': 'Description', 'canonical': 'Canonical', 'robots': 'Robots',
                  'viewport': 'Viewport', 'headings': 'Заголовки', 'fingerprint': 'Текст', 'images': 'Изображения'}
        changed = [label for key, label in fields.items() if old[key] != current[key]]
    created = datetime.now(UTC).isoformat()
    result = dict(report, changed=changed, has_previous=bool(previous))
    snapshot = uuid4().hex
    db.execute('INSERT INTO competitor_snapshots VALUES (?,?,?,?,?)',
               (snapshot, project_id, address, created, json.dumps(result, ensure_ascii=False)))
    db.execute('''DELETE FROM competitor_snapshots WHERE project_id=? AND id NOT IN (
                  SELECT id FROM competitor_snapshots WHERE project_id=?
                  ORDER BY created DESC, rowid DESC LIMIT 100)''', (project_id, project_id))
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
