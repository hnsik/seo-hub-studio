"""Compare supplied dated estimates without mixing sources or geographic scopes."""
from collections import defaultdict
from fractions import Fraction

DIMENSIONS = ('query', 'country', 'language', 'engine', 'source', 'region', 'city', 'device')

def compare(rows, offset=0):
    series = defaultdict(lambda: defaultdict(set))
    for row in rows:
        if row['volume'] is not None:
            series[tuple(row[key] for key in DIMENSIONS)][row['date']].add(row['volume'])
    results = []
    for dimensions, dates in series.items():
        if len(dates) < 2:
            continue
        previous, latest = sorted(dates)[-2:]
        if len(dates[previous]) != 1 or len(dates[latest]) != 1:
            continue
        before, = dates[previous]
        after, = dates[latest]
        results.append(dict(zip(DIMENSIONS, dimensions), previous=previous, latest=latest,
                            before=before, after=after, delta=after - before,
                            percent=round(float(Fraction(100 * (after - before), before)), 2) if before else None))
    results.sort(key=lambda entry: (-abs(entry['delta']), *(entry[key] for key in DIMENSIONS)))
    return {'total': len(results), 'items': results[offset:offset + 30]}

def scenarios(volume, placements):
    if type(volume) is not int or not 0 <= volume <= 10**12:
        raise ValueError('Укажите целую частотность от 0 до 1 трлн.')
    if not isinstance(placements, list) or len(placements) != 3 or any(
            type(rate) not in (int, float) or not 0 <= rate <= 100 for rate in placements):
        raise ValueError('Укажите три значения CTR от 0 до 100%.')
    if placements != sorted(placements):
        raise ValueError('CTR должны идти от консервативного к оптимистичному.')
    return [round(Fraction(volume) * Fraction(str(rate)) / 100) for rate in placements]
