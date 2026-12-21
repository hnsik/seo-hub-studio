"""Compare first-screen PNGs without querying third-party sites or keeping page content."""
import argparse
from base64 import b64decode
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backup import make_backup, restore_backup
from import_capture import CAPTURE_POLICY, prepare_capture
from import_measurements import collect
from site_screenshots import PROFILES, take_pair
from storage import Store

EXAMPLES = {
    'gradient': """
        <style>
        body{margin:0;color:#14233c;font-family:system-ui,sans-serif}
        header{background:#0f3553;color:white;height:68px}
        section{box-sizing:border-box;padding:48px 28px;min-height:660px;color:#eef9f5;
          background:linear-gradient(155deg,#123047,#184952 45%,#167277);text-align:center}
        h1{color:#fff;font-size:64px;line-height:105%;font-weight:800}
        p{font-size:20px;line-height:150%}
        @media(max-width:599px){h1{font-size:34px}section{padding:20px 14px;min-height:580px}}
        </style>
        <header>Atlas</header><section><div><h1>Coastal trails</h1>
        <p>Walk from the lighthouse to the bay. Allow two hours for the round trip.</p></div></section>""",
    'split': """
        <style>
        body{margin:0;color:#162441;background:#e9eee4;font-family:system-ui,sans-serif}
        section{display:grid;grid-template-columns:45% 55%;min-height:540px;background:#f8f7f4}
        .intro{padding:28px}h1{font-size:40px;line-height:110%}
        figure{background:linear-gradient(125deg,#188b85,#214677);margin:0}
        @media(max-width:1023px){section{grid-template-columns:100%;grid-template-rows:1fr 280px}}
        </style>
        <section><div class="intro"><h1>Forest shelter</h1><p>Find the trail from the station.</p></div>
        <figure></figure></section>""",
    'nested': """
        <style>
        body{margin:0;color:#142027;background:#fff;font-family:system-ui,sans-serif}
        .hero{background:#214689;padding:30px 20px;min-height:430px;color:white}
        .shell{background:#eee}.inner{background:transparent}
        h1{font-size:40px;font-weight:900;letter-spacing:1px}
        p{line-height:160%;font-size:19px;color:#feeeaa}
        @media(max-width:599px){.hero{background:#322d52}}@media(min-width:1024px){.hero{background:#183367}}
        </style>
        <div class="shell"><div class="hero"><div class="inner"><h1>City museum</h1>
        <p>Our new exhibition opens on Friday.</p></div></div></div>""",
}


def measure(html):
    with TemporaryDirectory() as root, patch('importer.fetch_resource', side_effect=AssertionError('Network disabled')):
        source = Store(Path(root) / 'source')
        capture = prepare_capture({}, source.assets, html, '', {})
        project, _ = capture.prepare_project(source.assets, collect(capture))
        saved = source.create(project)
        target = Store(Path(root) / 'restored')
        restored = restore_backup(make_backup(saved, source.assets), target)
        reopened = target.get(restored['id'])
        if reopened['blocks'] != saved['blocks']:
            raise ValueError('Содержимое блоков изменилось после резервного копирования.')
        rows = []
        for width in sorted(PROFILES):
            pair = take_pair(capture.document, CAPTURE_POLICY, reopened, target.assets, width)
            rows.append(dict(width=width, height=pair['height'], **pair['difference'],
                             original=sha256(b64decode(pair['original'], validate=True)).hexdigest()))
        return rows


def compare(current, baseline):
    if set(current) != set(baseline):
        raise ValueError('Для сравнения требуется один и тот же набор примеров.')
    regressions = []
    for name, group in current.items():
        for row, old in zip(group, baseline[name], strict=True):
            if any(row[key] != old[key] for key in ('original', 'width', 'height')):
                raise ValueError(f'Изменился исходный PNG для {name} при ширине {row["width"]}.')
            delta = row['mean'] - old['mean']
            print(f'{name} {row["width"]} px   {old["mean"]:.3f} → {row["mean"]:.3f}   {delta:+.3f}')
            if delta > 0:
                regressions.append((name, row['width']))
    return regressions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='Путь для нового отчёта JSON')
    parser.add_argument('--baseline', type=Path, help='Предыдущий отчёт для того же Chromium и набора шрифтов')
    parser.add_argument('--html', type=Path, nargs='+', help='Свои локальные UTF-8 файлы со встроенными стилями')
    args = parser.parse_args()
    if args.baseline and args.output.resolve() == args.baseline.resolve():
        parser.error('Укажите разные файлы для исходного и нового отчёта.')
    files = args.html or []
    if args.output.suffix.lower() != '.json' or any(p.resolve() == args.output.resolve() for p in files):
        parser.error('Для отчёта нужен отдельный файл .json.')
    if any(not p.is_file() or p.stat().st_size > 1024 * 1024 for p in files):
        parser.error('Укажите существующие HTML-файлы размером не более 1 МиБ каждый.')
    examples = {p.name: p.read_text(encoding='utf-8-sig') for p in files} if files else EXAMPLES
    if files and len(examples) != len(files):
        parser.error('Имена HTML-файлов должны различаться.')
    results = {name: measure(source) for name, source in examples.items()}
    args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'Макетов {len(results)}, пар PNG {sum(map(len, results.values()))}.')
    if args.baseline and compare(results, json.loads(args.baseline.read_text(encoding='utf-8'))):
        raise SystemExit('Есть профили с увеличившимся отклонением. Проверьте отчёт.')


if __name__ == '__main__':
    main()
