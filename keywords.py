"""Transparent, language-aware keyword clustering over imported GEO data."""
from collections import defaultdict
import csv
from io import StringIO
import re
import unicodedata

STOP = set('a an and at by de del do da des di el en for from in la le les of on ou para por the to uma un van vs в и из к на о об от по с у для'.split())
MARKERS = {
    'comparative': {'vs', 'versus', 'compare', 'comparar', 'comparison', 'comparación', 'comparação', 'сравнение', 'сравнить'},
    'informational': {'how', 'what', 'where', 'when', 'why', 'como', 'cómo', 'que', 'qué', 'donde', 'dónde', 'как', 'что', 'где', 'почему'},
    'navigational': {'login', 'log-in', 'signin', 'official', 'oficial', 'вход', 'официальный'},
    'commercial': {'price', 'pricing', 'buy', 'purchase', 'comprar', 'preço', 'precio', 'цена', 'купить'},
}
THRESHOLD = .6

def tokens(text):
    normalized = unicodedata.normalize('NFKC', text).casefold()
    return re.findall(r'[^\W_]+', normalized, re.UNICODE)

def intent(words, question):
    hits = {kind: sorted(set(words) & vocabulary) for kind, vocabulary in MARKERS.items()}
    if question:
        hits['informational'].append('?')
    matched = [kind for kind, evidence in hits.items() if evidence]
    return ('mixed' if len(matched) > 1 else matched[0] if matched else 'unknown',
            sorted({word for kind in matched for word in hits[kind]}))

def clusters(rows):
    unique = {}
    for row in rows:
        words = tokens(row['query'])
        if not words:
            continue
        key = (row['language'].lower(), ' '.join(words))
        if key not in unique:
            category, evidence = intent(words, row['query'].strip().endswith('?'))
            signature = frozenset(word for word in words if word not in STOP) or frozenset(words)
            unique[key] = dict(query=row['query'], language=row['language'], kind=category,
                               evidence=evidence, geo=set(), sources=set(), signature=signature)
        unique[key]['geo'].add(row['country'])
        unique[key]['sources'].add(row['source'])

    groups = []
    buckets = defaultdict(list)
    for entry in sorted(unique.values(), key=lambda item: (
            item['language'].lower(), item['kind'], len(item['signature']), item['query'].casefold())):
        signature = entry.pop('signature')
        best = None
        best_score = 0
        candidates = {}
        language, category = entry['language'].lower(), entry['kind']
        for word in sorted(signature):
            for group in buckets[(language, category, word)]:
                candidates[group['id']] = group
        for ident in sorted(candidates):
            group = candidates[ident]
            reference = group['signature']
            score = len(signature & reference) / len(signature | reference)
            if score >= THRESHOLD and score > best_score:
                best, best_score = group, score
        if best is None:
            best = dict(id=len(groups) + 1, label=entry['query'], signature=signature,
                        language=entry['language'], kind=entry['kind'], queries=[])
            groups.append(best)
            for word in signature:
                buckets[(language, category, word)].append(best)
        entry['geo'] = sorted(entry['geo'])
        entry['sources'] = sorted(entry['sources'])
        best['queries'].append(entry)
    for group in groups:
        del group['signature']
    return sorted(groups, key=lambda group: (-len(group['queries']), group['id']))

def export_clusters(groups, include_pages=False):
    writer_output = StringIO(newline='')
    writer = csv.writer(writer_output)
    fields = ('cluster', 'label', 'language', 'intent', 'query', 'geo', 'evidence', 'source')
    writer.writerow((*fields, 'page') if include_pages else fields)

    def cell(value):
        return "'" + value if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')) else value

    for group in groups:
        for row in group['queries']:
            row_values = (group['id'], group['label'], group['language'], group['kind'], row['query'],
                          ', '.join(row['geo']), ', '.join(row['evidence']), ', '.join(row['sources']))
            if include_pages:
                row_values += (group['page'],)
            writer.writerow(cell(value) for value in row_values)
    return writer_output.getvalue().encode('utf-8-sig')
