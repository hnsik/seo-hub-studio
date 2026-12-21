"""Read bounded Wayback observations for one explicitly supplied DNS name."""
from collections import Counter
from datetime import UTC, datetime
from html.parser import HTMLParser
import json
import re
from urllib.parse import quote, urlencode, urljoin, urlsplit

from competitors import summarize
from domain_expiration import normalize_domain
from importer import HTML_TYPES, fetch_resource
from render import external
from site_health import decode

WAYBACK = 'https://web.archive.org'
CDX = WAYBACK + '/cdx/search/cdx'
MAX_CAPTURES = 60


def capture_time(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{14}', value):
        raise ValueError('Некорректное время снимка Wayback.')
    return datetime.strptime(value, '%Y%m%d%H%M%S').replace(tzinfo=UTC).isoformat()


def root_address(value, name):
    if not isinstance(value, str) or len(value) > 512 or not external(value):
        raise ValueError('Укажите адрес исторической главной страницы.')
    parts = urlsplit(value)
    if (normalize_domain(parts.hostname) != name or parts.path not in ('', '/')
            or parts.query or parts.fragment or parts.port not in (None, 443 if parts.scheme == 'https' else 80)):
        raise ValueError('Снимок относится к другому адресу.')
    return value


def replay(stamp, original, raw=False):
    modifier = 'id_' if raw else ''
    return f'{WAYBACK}/web/{stamp}{modifier}/' + quote(original, safe=':/%[]')


def history(value):
    name = normalize_domain(value)
    query = urlencode([
        ('url', name + '/'), ('matchType', 'exact'), ('output', 'json'), ('fl', 'timestamp,original'),
        ('filter', 'statuscode:200'), ('filter', 'mimetype:text/html'),
        ('collapse', 'timestamp:4'), ('limit', MAX_CAPTURES),
    ])
    try:
        payload, _, _ = fetch_resource(CDX + '?' + query, {'application/json', 'text/plain'},
                                       128_000, time_limit=10, same_origin=True)
        index = json.loads(payload) if payload.strip() else []
    except ValueError:
        return dict(name=name, status='unavailable', captures=[])
    if not isinstance(index, list) or (index and index[0] != ['timestamp', 'original']):
        return dict(name=name, status='unavailable', captures=[])
    items = {}
    for row in index[1:MAX_CAPTURES + 1]:
        if not isinstance(row, list) or len(row) != 2:
            continue
        stamp, original = row
        try:
            archived = capture_time(stamp)
            address = root_address(original, name)
        except ValueError:
            continue
        items.setdefault(stamp[:4], dict(timestamp=stamp, at=archived, original=address, url=replay(stamp, address)))
    return dict(name=name, status='found' if items else 'empty',
                captures=sorted(items.values(), key=lambda item: item['timestamp'], reverse=True))


class OutboundLinks(HTMLParser):
    def __init__(self, address, owner):
        super().__init__()
        self.address = address
        self.owner = owner
        self.links = Counter()

    def handle_starttag(self, tag, attributes):
        if tag != 'a':
            return
        href = dict(attributes).get('href')
        if not href or len(href) > 1800:
            return
        try:
            url = urljoin(self.address, href)
            host = urlsplit(url).hostname if external(url) else None
            target = normalize_domain(host) if host else None
        except ValueError:
            return
        if target and target.removeprefix('www.') != self.owner.removeprefix('www.'):
            self.links[target] += 1


def analyze(raw):
    name = normalize_domain(raw.get('name'))
    stamp = raw.get('timestamp')
    archived = capture_time(stamp)
    original = root_address(raw.get('original'), name)
    address = replay(stamp, original, raw=True)
    result = dict(name=name, at=archived, source=replay(stamp, original), status='unavailable')
    try:
        payload, final, charset = fetch_resource(address, HTML_TYPES, 650_000, time_limit=12, same_origin=True)
    except ValueError:
        return result
    if final != address:
        return result
    html = decode(payload, charset)
    page = summarize(html, original)
    links = OutboundLinks(original, name)
    links.feed(html)
    links.close()
    details = []
    outbound = links.links.total()
    if outbound >= 30 and len(links.links) >= 10:
        details.append('В снимке много исходящих ссылок на разные домены.')
    canonical = urlsplit(page['canonical']).hostname if page['canonical'] else None
    if canonical and canonical.removeprefix('www.') != name.removeprefix('www.'):
        details.append('Canonical указывает на другой домен.')
    return dict(result, status='found', title=page['title'], description=page['description'],
                headings=page['headings'][:8], terms=list(page['terms'])[:12],
                outbound=outbound, link_hosts=[dict(host=host, count=count) for host, count in links.links.most_common(12)],
                observations=details)


def backlink_evidence(db, project, name):
    owner = name.removeprefix('www.')
    hosts = {owner, 'www.' + owner}
    unique = set()
    sources = []
    for row in db.execute('''SELECT provider,scope,day,body FROM (
        SELECT provider,scope,day,body,
          row_number() OVER(PARTITION BY provider,scope ORDER BY day DESC,created DESC,id DESC) AS rank
        FROM backlink_reports WHERE project=?)
        WHERE rank=1 ORDER BY day DESC,provider,scope LIMIT 20''', (project,)):
        links = [(link['source_url'], link['target_url']) for link in json.loads(row['body'])
                 if urlsplit(link['target_url']).hostname in hosts]
        if links:
            unique.update(links)
            sources.append(dict(provider=row['provider'], scope=row['scope'], day=row['day'], count=len(links)))
    return dict(count=len(unique), sources=sources)
