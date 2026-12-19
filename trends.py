"""Compare supplied dated estimates without mixing sources or geographic scopes."""
from collections import defaultdict
from datetime import date, timedelta
from fractions import Fraction
from statistics import mean

from keywords import tokens

PERIODS = (7, 30, 90, 180, 365)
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

def seasonality(points, anchor):
    """Find recurring peaks in the two most recent complete calendar years."""
    first = anchor.year - 2
    monthly = defaultdict(list)
    for day, value in points:
        if first <= day.year < anchor.year:
            monthly[day.year, day.month].append(value)
    if len(monthly) != 24:
        return []
    averages = {key: mean(values) for key, values in monthly.items()}
    baselines = {year: mean(averages[year, month] for month in range(1, 13)) for year in (first, first + 1)}
    if not all(baselines.values()):
        return []
    return [month for month in range(1, 13) if all(
        averages[year, month] >= 1.5 * baselines[year] for year in baselines
    )]


def temporary_spike(points, recent_start, days):
    best = None
    for (earlier, before), (day, value), (later, after) in zip(points, points[1:], points[2:]):
        if day < recent_start or (later - earlier).days > min(30, days):
            continue
        baseline = (before + after) / 2
        if baseline > 0 and value >= 2 * baseline and value >= 1.5 * max(before, after):
            if best is None or value - baseline > best['value'] - best['baseline']:
                best = dict(date=day.isoformat(), value=value, baseline=round(baseline, 2))
    return best


def new_related(rows, anchor, recent_start):
    groups = defaultdict(dict)
    end = anchor.isoformat()
    for row in rows:
        seed = row.get('seed_query', '')
        if row.get('relation') != 'related' or not seed or row['date'] > end:
            continue
        dimensions = tuple(row[key] for key in DIMENSIONS if key != 'query')
        query = tuple(tokens(row['query']))
        if not query:
            continue
        group = groups[(dimensions, tuple(tokens(seed)))]
        if query not in group or row['date'] < group[query]['date']:
            group[query] = row
    cutoff = recent_start.isoformat()
    result = []
    for found in groups.values():
        if any(row['date'] < cutoff for row in found.values()):
            result.extend({key: row[key] for key in (*DIMENSIONS, 'date', 'seed_query')}
                          for row in found.values() if row['date'] >= cutoff)
    return sorted(result, key=lambda row: (row['date'], row['query'], row['source']), reverse=True)


def period_report(rows, options, offset=0):
    days = options.get('period')
    metric = options.get('metric', 'volume')
    if type(days) is not int or days not in PERIODS or metric not in ('volume', 'interest'):
        raise ValueError('Выберите период и тип показателя.')
    as_of = options.get('as_of', '')
    if not isinstance(as_of, str) or len(as_of) not in (0, 10):
        raise ValueError('Укажите дату окончания периода.')
    if not as_of:
        as_of = max((row['date'] for row in rows if row.get(metric) is not None), default='')
    if not as_of:
        as_of = max((row['date'] for row in rows), default='')
    if not as_of:
        return dict(total=0, items=[], related=[], related_count=0, windows=None, excluded=0)
    anchor = date.fromisoformat(as_of)
    if anchor.isoformat() != as_of:
        raise ValueError('Укажите дату в формате ГГГГ-ММ-ДД.')
    if anchor.toordinal() < 2 * days:
        raise ValueError('Недостаточный диапазон дат для двух периодов.')
    recent_start = anchor - timedelta(days=days - 1)
    earlier_start = recent_start - timedelta(days=days)
    earlier_end = recent_start - timedelta(days=1)
    series = defaultdict(lambda: defaultdict(set))
    for row in rows:
        value = row.get(metric)
        scale = row.get('interest_scale') if metric == 'interest' else None
        if value is None or (metric == 'interest' and not scale) or row['date'] > as_of:
            continue
        dimensions = tuple(row[key] for key in DIMENSIONS)
        series[dimensions, scale][date.fromisoformat(row['date'])].add(value)
    entries = []
    excluded = 0
    for (dimensions, scale), observed in series.items():
        points = sorted((day, next(iter(values))) for day, values in observed.items() if len(values) == 1)
        earlier = [value for day, value in points if earlier_start <= day <= earlier_end]
        recent = [value for day, value in points if day >= recent_start]
        if not earlier or not recent:
            excluded += 1
            continue
        before, after = mean(earlier), mean(recent)
        delta = round(after - before, 2)
        entries.append(dict(zip(DIMENSIONS, dimensions), scale=scale, before=round(before, 2), after=round(after, 2),
                            delta=delta, direction='up' if delta > 0 else 'down' if delta < 0 else 'flat',
                            percent=round(100 * (after - before) / before, 2) if before else None,
                            previous_count=len(earlier), recent_count=len(recent),
                            ambiguous=sum(len(values) > 1 for day, values in observed.items() if day >= earlier_start),
                            peak_months=seasonality(points, anchor), spike=temporary_spike(points, recent_start, days)))
    entries.sort(key=lambda row: (-abs(row['delta']), *(row[key] for key in DIMENSIONS), row['scale'] or ''))
    related = new_related(rows, anchor, recent_start)
    windows = (earlier_start.isoformat(), earlier_end.isoformat(), recent_start.isoformat(), anchor.isoformat())
    return dict(total=len(entries), items=entries[offset:offset + 30], windows=windows, excluded=excluded,
                related=related[:30], related_count=len(related))


def scenarios(volume, placements, exposure=100):
    if type(volume) is not int or not 0 <= volume <= 10**12:
        raise ValueError('Укажите целую частотность от 0 до 1 трлн.')
    if not isinstance(placements, list) or len(placements) != 3 or any(
            type(rate) not in (int, float) or not 0 <= rate <= 100 for rate in placements):
        raise ValueError('Укажите три значения CTR от 0 до 100%.')
    if type(exposure) not in (int, float) or not 0 <= exposure <= 100:
        raise ValueError('Укажите долю поисков с показом от 0 до 100%.')
    if placements != sorted(placements):
        raise ValueError('CTR должны идти от консервативного к оптимистичному.')
    impressions = Fraction(volume) * Fraction(str(exposure)) / 100
    return [round(impressions * Fraction(str(rate)) / 100) for rate in placements]
