"""Compare a local draft against public HTML and keep comparable snapshots."""
from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
import json
from urllib.parse import urljoin
from uuid import uuid4

from importer import Document, fetch_html
from keywords import STOP, tokens
from render import external, render

class Scan(Document):
    def __init__(self):
        super().__init__()
        self.canonical = ''
        self.viewport = False
        self.robots = ''
        self.link_count = 0
        self.image_count = 0
        self.no_alt = 0

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        data = dict(attrs)
        if tag == 'link' and 'canonical' in (data.get('rel') or '').lower().split() and not self.canonical:
            self.canonical = (data.get('href') or '')[:2000]
        if tag == 'meta':
            name = (data.get('name') or '').lower()
            if name == 'viewport':
                self.viewport = bool(data.get('content'))
            elif name == 'robots':
                self.robots = (data.get('content') or '')[:200]
        if not self.hidden:
            if tag == 'a' and data.get('href'):
                self.link_count += 1
            elif tag == 'img':
                self.image_count += 1
                self.no_alt += int('alt' not in data)

def summarize(html, address):
    scan = Scan()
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
    return {
        'address': address, 'title': scan.title.strip()[:240], 'description': scan.description,
        'canonical': canonical if external(canonical) else '', 'viewport': scan.viewport, 'robots': scan.robots,
        'headings': headings[:40], 'headings_total': len(headings), 'words': len(words),
        'links': scan.link_count, 'images': scan.image_count, 'missing_alt': scan.no_alt,
        'fingerprint': sha256(' '.join(words).encode()).hexdigest(),
        'terms': dict(candidates.most_common(200)),
    }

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
    return [dict(json.loads(row['payload']), created=row['created']) for row in db.execute(
        '''SELECT payload,created FROM competitor_snapshots WHERE project_id=? AND requested=?
           ORDER BY created DESC, id DESC LIMIT 5''', (project_id, address))]

def capture(project, directory, raw):
    address, slug = raw.get('url'), raw.get('page', '')
    if not isinstance(address, str) or len(address) > 2000 or not isinstance(slug, str):
        raise ValueError('Укажите публичный адрес страницы.')
    address = address.strip()
    if not external(address):
        raise ValueError('Введите публичный HTTP(S)-адрес.')
    ours, _ = render(project, directory, slug=slug)
    html, final_url = fetch_html(address)
    public = summarize(html, final_url)
    local = summarize(ours, project['base'])
    gap = [{'term': term, 'count': count} for term, count in public['terms'].items()
           if count >= 2 and term not in local['terms']]
    return address, dict(public=public, local=local, missing_terms=gap[:20])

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
    db.execute('INSERT INTO competitor_snapshots VALUES (?,?,?,?,?)',
               (uuid4().hex, project_id, address, created, json.dumps(result, ensure_ascii=False)))
    db.execute('''DELETE FROM competitor_snapshots WHERE project_id=? AND id NOT IN (
                  SELECT id FROM competitor_snapshots WHERE project_id=?
                  ORDER BY created DESC, id DESC LIMIT 100)''', (project_id, project_id))
    return dict(result, created=created)
