"""Compare saved evidence in one project. No live access or inferred rankings."""
from collections import Counter
import json
from statistics import median
from urllib.parse import urlsplit

import competitor_studies

REFERENCES = (
    'https://aviamastersfaq.co.uk/', 'https://avia-masters2.uk/', 'https://towerrushonlinegame.org/',
    'https://tower-rush-play.ca/', 'https://fallingpickaxe.cc/', 'https://lightningstormgame.ru/',
    'https://mainkr.vercel.app/', 'https://falling-pickaxe.vip/en', 'https://towerush.mobi/',
    'https://viper-royale.live/ru/', 'https://viperroyale.io/', 'https://wheel-out.ru/',
    'https://wheelout.best/', 'https://wheelout.org/', 'https://tappybird.ing/',
    'https://tappybirds.com/', 'https://tappy-bird-game.ru/',
)
HOSTING = {'vercel.app': 'Vercel', 'pages.dev': 'Cloudflare Pages', 'github.io': 'GitHub Pages',
           'netlify.app': 'Netlify', 'web.app': 'Firebase'}


def platform(address):
    host = (urlsplit(address).hostname or '').rstrip('.')
    return next((name for suffix, name in HOSTING.items() if host.endswith('.' + suffix)), '')


def row(item):
    report = json.loads(item['payload'])
    page = report['public']
    image = report.get('image') or {}
    profiles = image.get('profiles') or []
    phone = next((entry for entry in profiles if entry['width'] == 390), {})
    desktop = next((entry for entry in profiles if entry['width'] == 1366), {})
    blocks = page.get('blocks', {})
    coverage = report.get('coverage') or {}
    result = {key: page.get(key) for key in (
        'address', 'title', 'language', 'alternates', 'technology', 'structured', 'paths', 'fragments',
        'words', 'h1', 'h2', 'internal', 'external', 'missing_alt', 'images', 'status', 'viewport',
        'headings_total', 'download_ms', 'scripts')}
    for key in ('description', 'canonical'):
        result[key] = bool(page[key]) if key in page else None
    result.update(source=report.get('input', 'url'), requested=item['requested'], created=item['created'],
                  snapshot=item['id'], page=report.get('page'), revision=report.get('revision'),
                  platform=platform(page.get('address') or item['requested']),
                  blocks=blocks, order=page.get('block_order', []),
                  missing=sum(t['state'] == 'missing' for t in coverage['rows']) if coverage.get('status') == 'ok' else None,
                  topics=len(coverage['rows']) if coverage.get('status') == 'ok' else None,
                  phone_overflow=phone.get('overflow'), phone_small=phone.get('small'),
                  phone_targets=phone.get('small_targets'), phone_covered=phone.get('covered'),
                  mobile_headings=phone.get('visible_headings'), desktop_headings=desktop.get('visible_headings'),
                  loaded=image.get('loaded'), skipped=image.get('skipped'),
                  font=desktop.get('font'), background=desktop.get('background'), color=desktop.get('color'),
                  title_size=desktop.get('title_size'), phone_title_size=phone.get('title_size'))
    return result


def summarize(rows):
    patterns, fonts, colors, hosting = Counter(), Counter(), Counter(), Counter()
    words = []
    for item in rows:
        patterns.update(item['blocks'].keys())
        if item['font']:
            fonts[item['font']] += 1
        if item['background']:
            colors[item['background']] += 1
        if item['platform']:
            hosting[item['platform']] += 1
        if item['words'] is not None:
            words.append(item['words'])
    measured = [item for item in rows if item['phone_overflow'] is not None]
    return dict(total=len(rows), measured=len(measured),
                overflow=sum(item['phone_overflow'] > 0 for item in measured),
                median_words=median(words) if words else None, blocks=dict(patterns.most_common()),
                fonts=dict(fonts.most_common(8)), backgrounds=dict(colors.most_common(8)),
                hosting=dict(hosting.most_common()), structures=sum(bool(item['blocks']) for item in rows))


def compare(db, project, data):
    source = data.get('source', 'url')
    if source not in ('url', 'html'):
        raise ValueError('Выберите один тип источника.')
    study = None
    if data.get('study') is not None:
        if source != 'url':
            raise ValueError('Очередь содержит только сетевые загрузки.')
        study = competitor_studies.load(db, project, data['study'])
    saved = db.execute('''SELECT id,requested,created,payload FROM competitor_snapshots
                          WHERE project_id=? AND COALESCE(json_extract(payload,'$.input'),'url')=?
                          ORDER BY created DESC,rowid DESC LIMIT 100''', (project, source))
    rows, expired, failed, waiting = [], [], [], []
    if study:
        records = {item['id']: item for item in saved}
        for request in study['rows']:
            if request['state'] == 'error':
                failed.append(request['url'])
            elif request['state'] != 'ok':
                waiting.append(request['url'])
            elif request['snapshot'] in records:
                rows.append(row(records[request['snapshot']]))
            else:
                expired.append(request['url'])
    else:
        seen = set()
        for item in saved:
            if item['requested'] not in seen:
                rows.append(row(item))
                seen.add(item['requested'])
    return dict(rows=rows, summary=summarize(rows), expired=expired, failed=failed, waiting=waiting)
