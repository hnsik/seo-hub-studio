"""Compare editorial topics from static HTML and build an attributed review plan."""
import csv
from io import StringIO
from math import ceil

from importer import HEADINGS
from keywords import STOP, tokens
from research import spreadsheet_cell

# Generic headings do not by themselves identify a subject.
SKIP = STOP | set('how what when is are does can your you как что это где ли faq home menu меню главная содержание contents'.split())
LIMIT = 80


def outline(rows):
    sections = []
    current = None
    for tag, value in rows:
        if tag in HEADINGS or tag == 'accordion':
            heading, _, answer = value.partition('|') if tag == 'accordion' else (value, '', '')
            current = dict(title=heading[:240], words=0, terms=set(), question=tag == 'accordion' or heading.endswith('?'))
            sections.append(current)
            value = answer
        if current is None:
            current = dict(title='', words=0, terms=set(), question=False)
            sections.append(current)
        words = tokens(value)
        current['words'] += len(words)
        current['terms'].update(w for w in words if w not in SKIP)
        if tag == 'accordion':
            current = None
    return sections


def title_terms(title):
    return frozenset(w for w in tokens(title) if w not in SKIP)


def compare(reference, local, source_language, local_language):
    if source_language and local_language and source_language.split('-')[0].casefold() != local_language.split('-')[0].casefold():
        return dict(status='different_languages', rows=[], omitted=0)
    local_index = [(part, title_terms(part['title'])) for part in local]
    found = {}
    for topic in reference:
        key = title_terms(topic['title'])
        if not key:
            continue
        if key not in found or found[key]['words'] < topic['words']:
            found[key] = topic

    rows = []
    for key, topic in list(found.items())[:LIMIT * 2]:
        matches = []
        for part, heading in local_index:
            shared = key & heading
            heading_match = len(shared) >= ceil(.75 * len(key)) and len(shared) >= ceil(.5 * len(heading))
            mentioned = key <= part['terms']
            if heading_match or mentioned:
                # Only an identifiable section has an attributable amount of text.
                matches.append((heading_match, len(shared), part['words'], part['title']))
        match = max(matches, default=(False, 0, 0, ''))
        threshold = min(24, max(8, ceil(topic['words'] / 2)))
        state = ('missing' if not matches else 'mentioned' if not match[0] else
                 'brief' if match[2] < threshold else 'covered')
        rows.append(dict(topic=topic['title'], question=topic['question'], state=state, local_heading=match[3],
                         local_words=match[2] if match[0] else None, source_words=topic['words']))
    order = {'missing': 0, 'brief': 1, 'mentioned': 2, 'covered': 3}
    rows.sort(key=lambda row: (order[row['state']], not row['question']))
    return dict(status='ok', rows=rows[:LIMIT], omitted=max(0, len(found) - LIMIT))


ACTIONS = {
    'missing': 'Добавить раздел и подготовить собственные источники и примеры.',
    'mentioned': 'Проверить упоминание в тексте и при необходимости выделить отдельный раздел.',
    'brief': 'Дополнить существующий раздел ответом, примерами и источниками.',
}


def plan_csv(snapshot):
    output = StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(('page', 'source', 'input', 'captured', 'revision', 'topic', 'coverage', 'local_heading', 'action'))
    for row in snapshot['coverage']['rows']:
        if row['state'] in ACTIONS:
            writer.writerow(spreadsheet_cell(cell) for cell in
                            (snapshot['page'], snapshot['public']['address'], snapshot['input'], snapshot['created'],
                             snapshot['revision'], row['topic'], row['state'], row['local_heading'], ACTIONS[row['state']]))
    return output.getvalue().encode('utf-8-sig')
