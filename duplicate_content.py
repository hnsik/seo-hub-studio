"""Compare editorial text in pages from explicitly selected local projects."""
from collections import defaultdict
from hashlib import blake2b, sha256
from heapq import nsmallest

from editorial import pages, text_kind
from keywords import tokens

MAX_PROJECTS = 10
MIN_WORDS = 12
SKETCH_SIZE = 512
PAGE_THRESHOLD = 0.65
RESULT_LIMIT = 80
CONTENT_KINDS = {'hero', 'text', 'rich_text', 'features', 'facts', 'faq', 'steps', 'image', 'video',
                 'card', 'pros_cons', 'tabs', 'quote', 'timeline', 'glossary', 'comparison',
                 'background_video', 'animated_background', 'particle_layer'}


def identifiers(raw):
    if (not isinstance(raw, list) or not 1 <= len(raw) <= MAX_PROJECTS or
        any(not isinstance(ident, str) or len(ident) != 32 for ident in raw)):
        raise ValueError('Выберите от 1 до 10 проектов.')
    return list(dict.fromkeys(raw))


def normalize_page(project, page):
    paragraphs = defaultdict(list)
    page_words = []
    for block in page['blocks']:
        if text_kind(block['kind']) not in CONTENT_KINDS:
            continue
        parts = block['body'].splitlines()
        for part in parts:
            words = tokens(part)
            page_words.extend(words)
            if len(words) < MIN_WORDS:
                continue
            key = sha256(' '.join(words).encode()).digest()
            if len(paragraphs[key]) < 20:
                paragraphs[key].append((block['title'] or page['name'], part.strip()[:200]))
    location = dict(project_id=project['id'], project=project['name'], page=page['name'],
                    slug=page.get('slug', ''), language=page['lang'])
    if len(page_words) < MIN_WORDS:
        return location, paragraphs, None, set()
    fingerprint = sha256(' '.join(page_words).encode()).digest()
    shingles = {int.from_bytes(blake2b(' '.join(group).encode(), digest_size=8).digest())
                for group in zip(page_words, page_words[1:], page_words[2:])}
    return location, paragraphs, fingerprint, set(nsmallest(SKETCH_SIZE, shingles))


def similarity(left, right):
    common = left & right
    total = len(left) + len(right) - len(common)
    if not total or len(common) < PAGE_THRESHOLD * min(total, SKETCH_SIZE):
        return 0
    if total <= SKETCH_SIZE:
        return len(common) / total
    sample = set(nsmallest(SKETCH_SIZE, left | right))
    return len(common & sample) / SKETCH_SIZE


def compare(projects):
    entries = [normalize_page(project, page) for project in projects for page in pages(project)]
    by_paragraph = defaultdict(list)
    for location, paragraphs, _, _ in entries:
        for key, occurrences in paragraphs.items():
            for title, excerpt in occurrences:
                by_paragraph[key].append(dict(location, block=title, excerpt=excerpt))
    groups = [locations for locations in by_paragraph.values() if len(locations) > 1]
    groups.sort(key=len, reverse=True)

    matches = []
    for index, (left, _, left_hash, left_sketch) in enumerate(entries):
        if left_hash is None:
            continue
        for right, _, right_hash, right_sketch in entries[index + 1:]:
            if right_hash is None:
                continue
            exact = left_hash == right_hash
            score = 1 if exact else similarity(left_sketch, right_sketch)
            if score < PAGE_THRESHOLD:
                continue
            different_language = left['language'].casefold() != right['language'].casefold()
            recommendation = (
                'Проверьте перевод основного текста и языковые версии страниц.'
                if different_language else
                'Если страницы решают одну задачу, объедините их или проверьте canonical. '
                'Если задачи различаются, добавьте разные примеры, источники или инструкции.'
            )
            matches.append(dict(left=left, right=right, exact=exact, similarity=round(score * 100),
                                recommendation=recommendation))
    matches.sort(key=lambda match: (match['exact'], match['similarity']), reverse=True)
    return dict(pages=len(entries), matches=matches[:RESULT_LIMIT], match_count=len(matches),
                paragraphs=[locations[:20] for locations in groups[:RESULT_LIMIT]], paragraph_count=len(groups))
