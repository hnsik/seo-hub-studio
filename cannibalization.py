"""Review competing query/page observations against the current local export."""
from collections import defaultdict
import csv
from datetime import UTC, datetime
from io import StringIO
from itertools import combinations
import json
from urllib.parse import urldefrag, urljoin, urlsplit

from analytics import LIMIT, number, report_dates
from indexing import property_contains
from internal_links import page_terms
from keywords import STOP, intent, tokens
from render import canonical
from site_audit import rendered_pages

RESULT_LIMIT = 50
NEGATIONS = {'not', 'no', 'without', 'не', 'без', 'sin', 'sem', 'sans', 'nicht', 'ohne'}


def read_csv(raw):
    try:
        reader = csv.DictReader(StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
        columns = ['provider', 'property', 'dimension', 'start', 'end', 'key', 'page', 'impressions', 'position']
        if not reader.fieldnames or not set(columns) <= set(reader.fieldnames) or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError('Нужны столбцы отчёта Google «Запрос и страница».')
        scope = None
        seen = set()
        rows = []
        for line in reader:
            if None in line or any(line[key] is None for key in columns):
                raise ValueError('Строка CSV имеет неверное количество полей.')
            source = (line['property'], line['start'], line['end'])
            if line['provider'] != 'google' or line['dimension'] != 'query_page' or (scope and scope != source):
                raise ValueError('Используйте один ресурс Google, период и группировку «Запрос и страница».')
            if not scope:
                report_dates(line)
                scope = source
            query, page = line['key'].strip(), line['page'].strip()
            if query.startswith(("'=", "'+", "'-", "'@")):
                query = query[1:]
            if (not query or len(query) > 500 or len(page) > 2000 or len(source[0]) > 400 or
                    not property_contains(source[0], page) or (query, page) in seen):
                raise ValueError('Проверьте запросы, принадлежность URL ресурсу и дубликаты строк.')
            seen.add((query, page))
            try:
                impressions = int(line['impressions'])
                position = float(line['position']) if line['position'].strip() else None
            except ValueError as exc:
                raise ValueError('Проверьте числовые значения показов и позиций.') from exc
            if not 0 <= impressions < 10**15 or position is not None and (number(position) is None or position <= 0):
                raise ValueError('Недопустимое число показов или средняя позиция.')
            rows.append(dict(key=query, page=page, impressions=impressions, position=position))
            if len(rows) > LIMIT:
                raise ValueError(f'В одном отчёте допускается до {LIMIT} строк.')
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError('Проверьте формат CSV и кодировку UTF-8.') from exc
    if not rows:
        raise ValueError('CSV не содержит наблюдений.')
    return dict(provider='google', dimension='query_page', target=scope[0], start=scope[1], end=scope[2],
                rows=rows, fetched=datetime.now(UTC).isoformat(), source='csv')


def address_key(address):
    parsed = urlsplit(address)
    return (parsed.scheme.lower(), parsed.netloc.lower(), parsed.path or '/', parsed.query)


def local_evidence(project, directory):
    root = canonical(project)
    if not root:
        return {}
    pages = rendered_pages(project, directory)
    incoming = defaultdict(set)
    index = {}
    for filename, (slug, page, markup) in pages.items():
        url = urljoin(root, filename) if slug else root
        entry = dict(title=page['title'], canonical='' if slug == '404' else url,
                     terms=page_terms(page), filename=filename)
        index[address_key(url)] = index[address_key(urljoin(root, filename))] = entry
    for filename, (_, _, markup) in pages.items():
        for link in markup.links:
            try:
                destination = index.get(address_key(urljoin(urljoin(root, filename), urldefrag(link).url)))
            except ValueError:
                continue
            if destination and destination['filename'] != filename:
                incoming[destination['filename']].add(filename)
    for page in index.values():
        page['incoming'] = sorted(incoming[page['filename']])
    return index


def compare(project, directory, report):
    observations = []
    for row in report['rows'][:LIMIT]:
        page = row.get('page', '')
        if not row.get('impressions') or not property_contains(report['target'], page):
            continue
        words = tuple(tokens(row['key']))
        if not words:
            continue
        meaningful = frozenset(w for w in words if w not in STOP)
        qualifiers = frozenset(w for w in words if w in NEGATIONS or any(c.isdigit() for c in w))
        category = intent(words, row['key'].strip().endswith('?'))[0]
        observations.append((row, words, meaningful, qualifiers, category))

    groups = {}
    for left, right in combinations(observations, 2):
        a, b = left[0], right[0]
        if address_key(a['page']) == address_key(b['page']):
            continue
        exact = left[1] == right[1]
        if not exact:
            common = left[2] & right[2]
            if (left[3:] != right[3:] or len(common) < 2 or
                    len(common) / len(left[2] | right[2]) < .75):
                continue
        a, b = sorted((a, b), key=lambda row: row['page'])
        pair = (a['page'], b['page'])
        group = groups.setdefault(pair, dict(count=0, best=None, score=(-1, -1)))
        group['count'] += 1
        score = (int(exact), min(a['impressions'], b['impressions']))
        if score > group['score']:
            group.update(score=score, best=(a, b))
    index = local_evidence(project, directory) if groups else {}
    results = []
    for urls, group in sorted(groups.items(), key=lambda entry: entry[1]['score'], reverse=True)[:RESULT_LIMIT]:
        evidence = [index.get(address_key(url)) for url in urls]
        pages = []
        for obs, local in zip(group['best'], evidence):
            pages.append(dict(url=obs['page'], query=obs['key'], impressions=obs['impressions'], position=obs.get('position'),
                              local=None if local is None else {k: local[k] for k in ('title', 'canonical', 'incoming')}))
        shared = None
        tips = []
        if all(evidence):
            a, b = evidence
            total = a['terms'] | b['terms']
            if total:
                shared = round(100 * len(a['terms'] & b['terms']) / len(total))
            if a['filename'] == b['filename']:
                tips.append('Оба URL ведут к одной локальной странице. Проверьте canonical и единый адрес внутренних ссылок.')
            elif shared is not None and shared >= 60:
                tips.append('Если страницы отвечают на один вопрос, рассмотрите объединение и обновите ссылки на основной URL.')
            else:
                tips.append('Разведите поисковые намерения в заголовках и структуре разделов страниц.')
            if any(not p['incoming'] for p in evidence):
                tips.append('Проверьте перелинковку. Для страницы без входящих ссылок подберите подходящий раздел сайта.')
        else:
            tips.append('Сопоставьте адреса с экспортом проекта, затем проверьте структуру страниц и canonical на опубликованном сайте.')
        results.append(dict(match='exact' if group['score'][0] else 'similar', pages=pages, combinations=group['count'],
                            shared_percent=shared, recommendations=tips))
    return dict(target=report['target'], start=report['start'], end=report['end'], source=report.get('source', 'api'),
                revision=project['revision'], rows=len(report['rows']), total=len(groups), pairs=results)


def saved(db, ident):
    row = db.execute('SELECT body FROM analytics_query_pages WHERE project_id=?', (ident,)).fetchone()
    return json.loads(row[0]) if row else None
