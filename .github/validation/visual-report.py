"""Summarize completed measurements without assigning scores to missing screenshots."""
import csv
import json
import os
from pathlib import Path
import sys

directory = Path(sys.argv[1])
summary = json.loads((directory / 'summary.json').read_text(encoding='utf-8-sig'))
measurements = directory / 'measurements.jsonl'
by_url = {}
if measurements.exists():
    for line in measurements.read_text(encoding='utf-8').splitlines():
        row = json.loads(line)
        key = row['url'], row['width']
        if key not in by_url or row['attempt'] >= by_url[key]['attempt']:
            by_url[key] = row
widths = (390, 768, 1366)
header = ['URL']
for width in widths:
    header.extend([f'{width} px', f'{width} px Δ > 16', f'{width} px среднее Δ'])
header.append('Все ширины за одну попытку')
rows = []
for url in summary['references']:
    values = []
    for width in widths:
        measurement = by_url.get((url, width))
        if measurement:
            percentage = 100 * measurement['different'] / measurement['total']
            significant = 100 * measurement['above16'] / measurement['total']
            values.extend([f'{percentage:.2f}%', f'{significant:.2f}%', str(measurement['mean'])])
        else:
            values.extend(['—'] * 3)
    completed = url not in summary['failed_after_retry']
    rows.append([url, *values, 'Да' if completed else 'Нет'])
with (directory / 'comparison.csv').open('w', encoding='utf-8-sig', newline='') as stream:
    writer = csv.writer(stream)
    writer.writerows([header, *rows])
with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as stream:
    print('## Снимки исходной и восстановленной страниц', file=stream)
    print('\nДоля различающихся пикселей при каждой ширине. Прочерк означает отсутствие измерения. '
          'Если захват повторялся, приведён последний полученный результат для данной ширины.\n', file=stream)
    for fields in [header, ['---'] * len(header), *rows]:
        print('| ' + ' | '.join(fields) + ' |', file=stream)
