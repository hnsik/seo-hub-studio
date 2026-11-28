"""Review new entries from user-selected public game release feeds."""
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html.parser import HTMLParser
from ipaddress import ip_address
import json
import logging
import re
from sqlite3 import Error as SQLiteError
from time import time
from urllib.parse import urldefrag, urljoin, urlsplit
from uuid import uuid4
from xml.etree import ElementTree

import games
from importer import fetch_resource
from render import external
from storage import Conflict

FEED_TYPES = {'application/rss+xml', 'application/atom+xml', 'application/xml', 'text/xml'}
LIMIT = 1_000_000
PAGE_SIZE = 30
INTERVALS = (0, 6, 24, 168)
ATOM = '{http://www.w3.org/2005/Atom}'
MEDIA = '{http://search.yahoo.com/mrss/}'
XML_BASE = '{http://www.w3.org/XML/1998/namespace}base'


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS game_feeds (
        id TEXT PRIMARY KEY, url TEXT NOT NULL UNIQUE, developer TEXT NOT NULL, checked TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS game_discoveries (
        id TEXT PRIMARY KEY, feed TEXT NOT NULL REFERENCES game_feeds(id), found TEXT NOT NULL,
        reviewed INTEGER NOT NULL DEFAULT 0, game TEXT REFERENCES games(id), body TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS game_discoveries_reviewed ON game_discoveries(reviewed, found)')
    db.execute('''CREATE TABLE IF NOT EXISTS game_feed_schedule (
        feed TEXT PRIMARY KEY REFERENCES game_feeds(id), hours INTEGER NOT NULL,
        due INTEGER NOT NULL, error TEXT NOT NULL DEFAULT ''
    )''')


def address(value, base='', https=False):
    if not isinstance(value, str) or not value.strip() or len(value) > 500:
        return ''
    try:
        url = urldefrag(urljoin(base, value.strip()))[0]
        if len(url) > 500 or not external(url):
            return ''
        parts = urlsplit(url)
        if parts.username is not None or parts.port not in (None, 443 if parts.scheme == 'https' else 80):
            return ''
        if https and parts.scheme != 'https':
            return ''
        host = parts.hostname.rstrip('.')
        try:
            ip = ip_address(host)
        except ValueError:
            if '.' not in host or host.endswith(('.local', '.localhost')):
                return ''
        else:
            if not ip.is_global or ip.is_multicast or ip.is_reserved:
                return ''
        return url
    except ValueError:
        return ''


def add_feed(db, data):
    url = address(data.get('url'), https=True)
    developer = data.get('developer')
    if not url or not isinstance(developer, str) or not 0 < len(developer.strip()) <= games.FIELDS['developer']:
        raise ValueError('Укажите разработчика и публичный HTTPS-адрес его ленты RSS или Atom.')
    if db.execute('SELECT 1 FROM game_feeds WHERE url=?', (url,)).fetchone():
        raise Conflict('Этот источник уже добавлен.')
    ident = uuid4().hex
    db.execute('INSERT INTO game_feeds VALUES (?,?,?,?)', (ident, url, developer.strip(), ''))
    return get_feed(db, ident)


def get_feed(db, ident):
    if not isinstance(ident, str):
        raise ValueError('Выберите источник.')
    row = db.execute('SELECT * FROM game_feeds WHERE id=?', (ident,)).fetchone()
    if not row:
        raise KeyError('Источник не найден.')
    return dict(row)


class FeedText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def text(node, limit):
    if node is None:
        return ''
    value = ' '.join(node.itertext())
    parser = FeedText()
    parser.feed(value)
    parser.close()
    return ' '.join(' '.join(parser.parts).split())[:limit]


def publication(value, atom):
    try:
        timestamp = datetime.fromisoformat(value) if atom else parsedate_to_datetime(value)
        if timestamp.tzinfo is not None:
            timestamp = timestamp.astimezone(UTC)
        return timestamp.date().isoformat()
    except (TypeError, ValueError, OverflowError):
        return ''


def entry_data(node, base, atom):
    prefix = ATOM if atom else ''
    base = urljoin(base, node.get(XML_BASE, ''))
    title = text(node.find(prefix + 'title'), games.FIELDS['name'])
    if atom:
        links = node.findall(ATOM + 'link')
        official = next((url for link in links if link.get('rel', 'alternate') == 'alternate'
                         and (url := address(link.get('href'), urljoin(base, link.get(XML_BASE, ''))))), '')
        enclosures = (link for link in links if link.get('rel') == 'enclosure')
        media_key = 'href'
        description = node.find(ATOM + 'summary')
        if description is None:
            description = node.find(ATOM + 'content')
        date_value = node.findtext(ATOM + 'published', '')
    else:
        official = address(node.findtext('link', ''), base)
        enclosures = node.findall('enclosure')
        media_key = 'url'
        description = node.find('description')
        date_value = node.findtext('pubDate', '')
    if not title or not official:
        return None
    image = next((url for media in node.findall(MEDIA + 'thumbnail')
                  if (url := address(media.get('url'), base))), '')
    if not image:
        image = next((url for media in enclosures if media.get('type', '').startswith('image/')
                      and (url := address(media.get(media_key), base))), '')
    category = node.find(prefix + 'category')
    tag = (category.get('label') or category.get('term') or '') if atom and category is not None else text(category, 100)
    return dict(name=title, source=official, category=tag.strip()[:games.FIELDS['category']], media=image,
                description=text(description, games.FIELDS['description']), published=publication(date_value, atom))


def entries(payload, source, encoding):
    try:
        xml = payload.decode(encoding if encoding.lower() != 'utf-8' else 'utf-8-sig')
        if re.search(r'<!\s*(DOCTYPE|ENTITY)\b', xml, re.IGNORECASE):
            raise ValueError('Ленты с объявлениями DTD и сущностей не поддерживаются.')
        root = ElementTree.fromstring(xml)
    except (LookupError, UnicodeError, ElementTree.ParseError) as exc:
        raise ValueError('Сайт вернул некорректную ленту XML.') from exc
    base = urljoin(source, root.get(XML_BASE, ''))
    atom = root.tag == ATOM + 'feed'
    channel = root.find('channel') if root.tag == 'rss' else None
    if atom:
        nodes = root.findall(ATOM + 'entry')
    elif channel is not None:
        base = urljoin(base, channel.get(XML_BASE, ''))
        nodes = channel.findall('item')
    else:
        raise ValueError('Поддерживаются ленты RSS 2.0 и Atom.')
    if len(nodes) > 500:
        raise ValueError('Лента должна содержать не более 500 записей.')
    return [entry for node in nodes if (entry := entry_data(node, base, atom))]


def scan(store, ident):
    with store.connect() as db:
        feed = get_feed(db, ident)
    payload, source, encoding = fetch_resource(feed['url'], FEED_TYPES, LIMIT, time_limit=12, same_origin=True)
    return record_scan(store, ident, entries(payload, source, encoding))


def import_feed(store, ident, payload):
    with store.connect() as db:
        feed = get_feed(db, ident)
    return record_scan(store, ident, entries(payload, feed['url'], 'utf-8'))


def record_scan(store, ident, observed):
    checked = datetime.now(UTC).isoformat()
    added = 0
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for entry in observed:
            key = sha256(f'{ident}\0{entry["source"]}'.encode()).hexdigest()
            added += db.execute('''INSERT OR IGNORE INTO game_discoveries (id,feed,found,body) VALUES (?,?,?,?)''',
                                (key, ident, checked, json.dumps(entry, ensure_ascii=False))).rowcount
        db.execute('UPDATE game_feeds SET checked=? WHERE id=?', (checked, ident))
        db.execute("UPDATE game_feed_schedule SET error='' WHERE feed=?", (ident,))
    return dict(added=added, observed=len(observed))


def schedule(db, ident, hours):
    get_feed(db, ident)
    if type(hours) is not int or hours not in INTERVALS:
        raise ValueError('Выберите интервал проверки ленты.')
    if not hours:
        db.execute('DELETE FROM game_feed_schedule WHERE feed=?', (ident,))
        return
    due = int(time()) + hours * 3600
    db.execute('''INSERT INTO game_feed_schedule VALUES (?,?,?,'') ON CONFLICT(feed) DO UPDATE SET
                  hours=excluded.hours,due=excluded.due,error='' WHERE game_feed_schedule.hours<>excluded.hours''',
               (ident, hours, due))


def check_due(store, now):
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM game_feed_schedule WHERE due<=? ORDER BY due,feed LIMIT 1', (now,)).fetchone()
        if not row:
            return False
        ident = row['feed']
        next_due = now + row['hours'] * 3600
        db.execute('UPDATE game_feed_schedule SET due=? WHERE feed=?', (next_due, ident))
    try:
        scan(store, ident)
    except (ValueError, OSError) as exc:
        with store.connect() as db:
            db.execute('UPDATE game_feed_schedule SET error=? WHERE feed=? AND due=?', (str(exc), ident, next_due))
    return True


def monitor(store, stop):
    while not stop.is_set():
        try:
            ran = check_due(store, int(time()))
        except SQLiteError:
            logging.getLogger(__name__).error('Could not check scheduled game feeds')
            ran = False
        stop.wait(1 if ran else 60)


def unread_count(db):
    return db.execute('SELECT COUNT(*) FROM game_discoveries WHERE reviewed=0').fetchone()[0]


def inbox(db, scope, feed, offset):
    if scope not in ('new', 'all') or not 0 <= offset <= 100_000:
        raise ValueError('Некорректный фильтр релизов.')
    filters = 'WHERE (? = \'\' OR d.feed = ?) AND (? = \'all\' OR d.reviewed = 0)'
    values = (feed, feed, scope)
    total = db.execute(f'SELECT COUNT(*) FROM game_discoveries d {filters}', values).fetchone()[0]
    items = db.execute(f'''SELECT d.*, f.developer FROM game_discoveries d JOIN game_feeds f ON f.id=d.feed
                           {filters} ORDER BY d.found DESC, d.rowid ASC LIMIT ? OFFSET ?''',
                       (*values, PAGE_SIZE, offset))
    feeds = db.execute('''SELECT f.*, COALESCE(s.hours,0) AS hours, s.due, s.error FROM game_feeds f
                          LEFT JOIN game_feed_schedule s ON s.feed=f.id ORDER BY f.developer,f.url''')
    return dict(total=total, new=unread_count(db), feeds=[dict(row) for row in feeds],
                items=[dict(id=row['id'], feed=row['feed'], developer=row['developer'], found=row['found'],
                            reviewed=bool(row['reviewed']), game=row['game'], **json.loads(row['body'])) for row in items])


def review(db, ident, game=None):
    if not isinstance(ident, str):
        raise ValueError('Выберите запись из ленты.')
    changed = db.execute('''UPDATE game_discoveries SET reviewed=1, game=COALESCE(?, game)
                            WHERE id=? AND reviewed=0''', (game, ident)).rowcount
    if not changed:
        if not db.execute('SELECT 1 FROM game_discoveries WHERE id=?', (ident,)).fetchone():
            raise KeyError('Запись из ленты не найдена.')
        raise Conflict('Запись из ленты уже просмотрена.')
