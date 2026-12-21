"""Optional, bounded evidence for a single competitor observation."""
from base64 import b64decode, b64encode
from datetime import UTC, datetime
import json
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

import backlinks
import domain_expiration
from importer import fetch_resource, origin
from render import external


def public_path(address, value):
    """A display URL for extracted resources, without query strings or fragments."""
    if not value or len(value) > 2000:
        return ''
    try:
        url = urljoin(address, value.strip())
        if external(url):
            parts = urlsplit(url)
            return parts._replace(query='', fragment='').geturl()[:2000]
    except ValueError:
        pass
    return ''


def site_files(address):
    from site_health import ROBOTS_TYPES, XML_TYPES, decode
    robots, sitemap = {}, {}
    result = dict(robots_file=robots, sitemap=sitemap)
    try:
        observed = {}
        raw, _, encoding = fetch_resource(urljoin(address, '/robots.txt'), ROBOTS_TYPES, 256_000, 6,
                                          observed, same_origin=True)
        parser = RobotFileParser()
        parser.parse(decode(raw, encoding).splitlines())
        robots.update(allowed=parser.can_fetch('*', address))
    except (ValueError, UnicodeError):
        pass
    robots['status'] = observed.get('status')
    observed = {}
    try:
        raw, _, _ = fetch_resource(urljoin(address, '/sitemap.xml'), XML_TYPES, 384_000, 6,
                                    observed, same_origin=True)
        xml = raw.decode('utf-8-sig')
        if '<!DOCTYPE' in xml.upper() or '<!ENTITY' in xml.upper():
            raise ValueError
        root = ElementTree.fromstring(xml)
        kind = root.tag.rsplit('}', 1)[-1]
        if kind not in ('urlset', 'sitemapindex'):
            raise ValueError
        entries = root.findall('{*}url' if kind == 'urlset' else '{*}sitemap')
        sitemap.update(kind=kind, total=len(entries))
        if kind == 'urlset':
            paths = set()
            for item in entries:
                loc = (item.findtext('{*}loc') or '').strip()
                if len(loc) <= 2000 and external(loc) and origin(loc) == origin(address):
                    paths.add(urlsplit(loc).path or '/')
            # A truncated inventory cannot support claims about disappearing paths.
            sitemap.update(paths=sorted(paths)[:250], complete=len(paths) == len(entries) <= 250)
    except (ValueError, ElementTree.ParseError):
        pass
    sitemap['status'] = observed.get('status')
    return result


def registration(address):
    try:
        report, doc = domain_expiration.lookup(urlsplit(address).hostname)
        dates = domain_expiration.event_dates(doc, 'registration') if doc else set()
        if len(dates) == 1:
            registered = dates.pop()
            days = (datetime.now(UTC) - datetime.fromisoformat(registered)).days
            if days >= 0:
                return dict(registered=registered, age_days=days, registry=report['source'])
    except (ValueError, OverflowError):
        pass
    return dict(age_days=None)


def link_evidence(db, project, address):
    try:
        url = backlinks.address(address)
    except ValueError:
        return {}
    for row in db.execute('''SELECT provider,day,body FROM backlink_reports WHERE project=?
                              ORDER BY day DESC,created DESC,rowid DESC LIMIT 20''', (project,)):
        sources = [item['source_url'] for item in json.loads(row['body']) if item['target_url'] == url]
        if sources:
            return dict(backlinks=len(sources), backlink_day=row['day'], backlink_provider=row['provider'],
                        referring_domains=len({urlsplit(source).hostname for source in sources}))
    return {}


def capture_image(html, width):
    import import_capture
    import site_screenshots as photos
    if type(width) is not int or width not in photos.PROFILES:
        raise ValueError('Неизвестная ширина снимка.')
    if not photos.WORKER.acquire(blocking=False):
        return dict(unavailable=True), None
    try:
        document, _, _, skipped = import_capture.snapshot(html, '')
        height = photos.PROFILES[width]
        program = photos.browser_program()
        if not program:
            return dict(unavailable=True), None
        png = photos.embedded_pair(program, [document.decode()], width, height)[0]
        return dict(width=width, height=height, skipped=skipped), b64decode(png, validate=True)
    except (OSError, ValueError, RuntimeError, RecursionError):
        return dict(unavailable=True), None
    finally:
        photos.WORKER.release()


def image(db, project, snapshot):
    if not isinstance(snapshot, str):
        raise ValueError('Выберите снимок.')
    row = db.execute('''SELECT png FROM competitor_images JOIN competitor_snapshots ON id=snapshot
                        WHERE project_id=? AND snapshot=?''', (project, snapshot)).fetchone()
    if row is None:
        raise KeyError('Изображение не найдено.')
    return row['png']


def difference(db, project, pair):
    import site_screenshots as photos
    a, b = (report.get('image') or {} for report in pair)
    if a.get('width') and (a['width'], a['height']) == (b.get('width'), b.get('height')):
        frames = [b64encode(image(db, project, row['snapshot'])) for row in pair]
        try:
            return photos.pixel_difference(*frames, a['width'], a['height'])
        except ValueError:
            return None


def sections(rows):
    """Keep bounded text evidence, indexed by heading and occurrence, without storing full pages."""
    import re
    from hashlib import sha256
    from importer import HEADINGS
    from keywords import tokens
    result = []
    section = None
    for tag, text in rows:
        if section is None or tag in HEADINGS or tag == 'accordion':
            if len(result) == 80:
                break
            if tag == 'accordion':
                title, _, text = text.partition('|')
            elif tag in HEADINGS:
                title, text = text, ''
            else:
                title = ''
            section = dict(title=title[:240], words=0, facts=[], hash=sha256())
            result.append(section)
        value = ' '.join(text.split())
        if value:
            section['hash'].update(value.encode() + b'\0')
            section['words'] += len(tokens(value))
            for number in re.finditer(r'\d+(?:[.,:/–-]\d+)*%?', value):
                if len(section['facts']) == 4:
                    break
                excerpt = value[max(0, number.start() - 32):number.start() + 54]
                if excerpt not in section['facts']:
                    section['facts'].append(excerpt)
        if tag == 'accordion':
            section = None
    for item in result:
        item['hash'] = item['hash'].hexdigest()
    return result


def section_changes(before, after):
    from collections import Counter
    if 'sections' not in before or 'sections' not in after:
        return None

    def index(items):
        seen, values = Counter(), {}
        for item in items:
            title = item['title'].casefold()
            seen[title] += 1
            values[title, seen[title]] = item
        return values

    first, last = (index(page['sections']) for page in (before, after))
    return [dict(before=first.get(key), after=last.get(key)) for key in dict.fromkeys([*first, *last])
            if first.get(key) != last.get(key)]
