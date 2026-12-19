"""Verify the FINAL V2.0 register and the test references, without importing the app."""
import argparse
import ast
from collections import Counter
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / 'docs/FEATURE_TESTS.md'


def read(path):
    return (ROOT / path).read_text(encoding='utf-8')


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def registry():
    section = read('SPECIFICATION.md').split('# 6. ПОЛНЫЙ РЕЕСТР', 1)[1].split('Дополнительно реализовать', 1)[0]
    spec = re.findall(r'^(\d+)\. (.+)\.$', section, re.M)
    require([int(i) for i, _ in spec] == list(range(1, 106)), 'Проверьте §6 FINAL V2.0')
    checklist = read('FEATURES_CHECKLIST.md')
    rows = re.findall(r'^\| (\d+) \| (.*?) \| (.*?) \|$', checklist, re.M)
    require([(i, title) for i, title, _ in rows] == spec, 'Названия или номера расходятся с §6')
    require(read('STATUS.md').endswith(checklist.split('\n', 2)[2]), 'Обновите реестр в STATUS.md')
    tasks = [line for line in read('TASKS.md').splitlines() if line.startswith('- [')]
    expected = []
    for i, title, info in rows:
        mark = 'x' if info.startswith('Проверено') else ' '
        expected.append(f'- [{mark}] {i}. {title} — {info}')
    require(expected == tasks, 'Список задач расходится с реестром')
    return rows


def methods():
    result = {}
    for path in sorted((ROOT / 'tests').glob('test_*.py')):
        module = ast.parse(read(path))
        for cls in module.body:
            if not isinstance(cls, ast.ClassDef):
                continue
            for fn in cls.body:
                if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name.startswith('test_'):
                    ident = f'{path.stem}.{cls.name}.{fn.name}'
                    require(ident not in result, f'Повтор метода {ident}')
                    result[ident] = fn.lineno
    return result


def verify_logs(logs, available, *, actions=False):
    observed = Counter()
    for path in logs:
        output = path.read_text(encoding='utf-8-sig', errors='replace')
        # A job log can contain build and upload steps after the unittest summary.
        if actions:
            output = re.sub(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ', '', output, flags=re.M)
        suffix = r'[ \t]*$' if actions else r'\s*\Z'
        endings = re.findall(r'^Ran (\d+) tests? in [0-9.]+s\s+OK' + suffix, output, re.M)
        require(len(re.findall(r'^Ran \d+ tests? in ', output, re.M)) == 1, f'{path} — нужен один запуск unittest')
        require(len(endings) == 1, f'{path} — нужен полный успешный журнал unittest -v без пропусков')
        names = re.findall(r'^test_\w+ \((test_\w+\.\w+\.test_\w+)\) \.\.\.', output, re.M)
        require(len(names) == int(endings[0]), f'{path} — число тестов не совпадает с журналом')
        observed.update(names)
    require(set(available) == set(observed), f'Расхождение тестов с кодом {set(available) ^ set(observed)}')
    require(all(n == 1 for n in observed.values()), 'Тест повторился в журналах')
    print(f'В журналах найдено {len(observed)} уникальных тестов из исходного кода.')


def matrix(rows, available):
    header = """# Связь 105 требований с исходным кодом и тестами

Нумерация взята из [§6 FINAL V2.0](../SPECIFICATION.md). Для каждого пункта указаны один из модулей и примеры проверок. Ссылка на файл открывает набор тестов, ссылка на метод ведёт к его определению. Один тест может относиться к нескольким требованиям.

Статус «Проверено» относится к конкретному сценарию из [реестра](../FEATURES_CHECKLIST.md). Некоторые проверки используют имитацию внешних API или эмуляцию экрана. Полнота функций, живые интеграции и готовность Windows к выпуску оцениваются отдельно в [критериях приёмки](RELEASE_VALIDATION.md) и [журнале прогонов](../TEST_RESULTS.md).

В корне репозитория запустите `python validation/check_features.py`. После изменения [связей](../validation/feature_tests.txt) пересоберите таблицу через `--write`. Для сопоставления с полным прогоном добавьте `--logs` и один или несколько файлов с выводом `unittest -v`. Все тесты должны встретиться ровно один раз и завершиться без пропусков. Для журналов GitHub Actions используйте `--windows-log` и `--package-log`. Сценарии из `validation` запускаются отдельно от unittest.

| № | Функция | Сценарий | Код | Примеры тестов |
| ---: | --- | --- | --- | --- |"""
    body = [header]
    mapping = [line.split() for line in read('validation/feature_tests.txt').splitlines()
               if line and not line.startswith('#')]
    for (i, title, info), (number, code, *tests) in zip(rows, mapping, strict=True):
        require(i == number and tests and (ROOT / code).is_file(), f'Проверьте строку {i} — {code}')
        links = []
        for item in tests:
            if item.startswith('validation:'):
                script = item.partition(':')[2]
                path = ROOT / 'validation' / (script + '.py')
                require(re.fullmatch(r'\w+', script) and path.is_file(), f'Пункт {i} — нет сценария {script}')
                links.append(f'[{script}](../validation/{script}.py)')
                continue
            module, _, prefix = item.partition(':')
            matches = [name for name in available if name.startswith('test_'+module+'.')
                       and name.rsplit('.', 1)[1].startswith('test_'+prefix)]
            require(matches, f'Пункт {i} — отсутствует проверка {item}')
            path = f'../tests/test_{module}.py'
            if prefix:
                first = min(matches, key=available.get)
                links.append(f'[{first.rsplit(".", 1)[1][5:]}]({path}#L{available[first]})')
            else:
                links.append(f'[{module}]({path})')
        status = info.partition(' — ')[0]
        body.append(f'| {i} | {title} | {status} | [{code}](../{code}) | {" · ".join(links)} |')
    return '\n'.join(body)+'\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    parser.add_argument('--logs', nargs='+', type=Path)
    parser.add_argument('--windows-log', type=Path, help='Журнал задания Windows tests в GitHub Actions')
    parser.add_argument('--package-log', type=Path, help='Журнал сборки Windows x64 до упаковки')
    args = parser.parse_args()
    rows, available = registry(), methods()
    text = matrix(rows, available)
    if args.logs:
        verify_logs(args.logs, available)
    if args.windows_log:
        verify_logs([args.windows_log], available, actions=True)
    if args.package_log:
        offline = {name for name in available if not name.startswith('test_browser.')}
        verify_logs([args.package_log], offline, actions=True)
    if args.write:
        MATRIX.write_text(text, encoding='utf-8')
    require(MATRIX.exists() and read(MATRIX) == text, 'Обновите docs/FEATURE_TESTS.md через --write')
    print(f'Сверены {len(rows)} требований с ТЗ, задачами, исходниками и ссылками на тесты.')


if __name__ == '__main__':
    main()
