"""Local keyword discovery and competition estimates from attributed CSV rows."""
import csv
from io import BytesIO, StringIO

from keywords import MARKERS, intent, tokens
from research import SERP_FACTORS, spreadsheet_cell

CONTEXT = ('country', 'region', 'city', 'language', 'engine', 'device', 'source')
PAGE_SIZE = 30
KINDS = ('all', 'suggestion', 'related', 'long_tail', 'question')


def latest(rows, separate_relationships):
    observations = {}
    for row in rows:
        words = tuple(tokens(row['query']))
        if not words:
            continue
        context = tuple(row[key].casefold() for key in CONTEXT) + (words,)
        if separate_relationships:
            context += (row.get('relation') or 'direct', tuple(tokens(row.get('seed_query', ''))))
        scores = (row['volume'],)
        if not separate_relationships:
            scores += tuple(row.get(name) for name in SERP_FACTORS)
        previous = observations.get(context)
        if previous is None or row['date'] > previous[0]['date']:
            observations[context] = (row, scores, False)
        elif row['date'] == previous[0]['date'] and scores != previous[1]:
            observations[context] = (previous[0], previous[1], True)
    return observations.values()


def describe(row):
    words = tokens(row['query'])
    question = row['query'].strip().endswith('?') or words[0] in MARKERS['informational']
    kind, evidence = intent(words, question)
    return dict(row, normalized=' '.join(words), kind=kind, evidence=evidence,
                question=question, long_tail=len(words) >= 4, relation=row.get('relation') or 'direct',
                seed_query=row.get('seed_query', ''))


def lookup(rows, options):
    mode = options.get('keyword_type', 'all')
    if mode not in KINDS:
        raise ValueError('Выберите тип запроса.')
    seed = options.get('seed', '')
    if not isinstance(seed, str) or len(seed) > 500:
        raise ValueError('Укажите исходную фразу длиной до 500 символов.')
    seed_words = tokens(seed)
    result = []
    for row, _, ambiguous in latest(rows, separate_relationships=True):
        if seed_words and tokens(row.get('seed_query', '')) != seed_words:
            continue
        item = describe(row)
        if mode in {'question', 'long_tail'} and not item[mode]:
            continue
        if mode in {'suggestion', 'related'} and item['relation'] != mode:
            continue
        if ambiguous:
            item['volume'] = None
        result.append(dict(item, ambiguous=ambiguous))
    result.sort(key=lambda row: (row['language'].casefold(), row['normalized'], row['country'], row['source']))
    return {'rows': result, 'total': len(result)}


def competition(rows, options):
    maximum = options.get('max_competition', 35)
    minimum = options.get('min_volume', 0)
    if (type(maximum) not in (int, float) or not 0 <= maximum <= 100 or
        type(minimum) is not int or not 0 <= minimum < 10 ** 12):
        raise ValueError('Проверьте порог конкуренции и минимальную частотность.')
    candidates = []
    incomplete = 0
    ambiguous_count = 0
    for row, scores, ambiguous in latest(rows, separate_relationships=False):
        if ambiguous:
            ambiguous_count += 1
            continue
        _, *factors = scores
        if any(factor is None for factor in factors):
            incomplete += 1
            continue
        score = sum(factors) / len(SERP_FACTORS)
        if score <= maximum and (not minimum or (row['volume'] is not None and row['volume'] >= minimum)):
            candidates.append(dict(describe(row), organic_score=round(score, 1),
                                   factors=dict(zip(SERP_FACTORS, factors))))
    candidates.sort(key=lambda row: (row['organic_score'], -(row['volume'] or 0), row['normalized']))
    return dict(rows=candidates, total=len(candidates), incomplete=incomplete, ambiguous=ambiguous_count)


def export_table(rows, for_competition):
    columns = ('query', 'normalized', *CONTEXT, 'date', 'volume', 'seed_query', 'relation', 'kind',
               'evidence', 'long_tail', 'question')
    columns += ('organic_score', *SERP_FACTORS) if for_competition else ('ambiguous',)
    yield columns
    for row in rows:
        cells = dict(row, evidence=', '.join(row['evidence']))
        yield [cells.get(key) for key in columns]


def export_csv(rows, for_competition=False):
    output = StringIO(newline='')
    writer = csv.writer(output)
    for line in export_table(rows, for_competition):
        writer.writerow(spreadsheet_cell(cell) for cell in line)
    return output.getvalue().encode('utf-8-sig')

def export_excel(rows, for_competition=False):
    try:
        from xlsxwriter import Workbook
    except ImportError as exc:
        raise ValueError('Для экспорта Excel установите зависимости из requirements-code.txt.') from exc
    output = BytesIO()
    with Workbook(output, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False}) as workbook:
        sheet = workbook.add_worksheet('Конкуренция' if for_competition else 'Запросы')
        heading = workbook.add_format({'bold': True, 'bg_color': '#E6EBF7'})
        lines = export_table(rows, for_competition)
        columns = next(lines)
        sheet.write_row(0, 0, columns, heading)
        for index, line in enumerate(lines, 1):
            sheet.write_row(index, 0, line)
        sheet.freeze_panes(1, 2)
        sheet.set_column(0, 1, 38)
        sheet.set_column(2, len(columns) - 1, 16)
        sheet.autofilter(0, 0, len(rows), len(columns) - 1)
    return output.getvalue()
