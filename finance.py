"""Project ledger. Amounts are stored as integer hundredths per currency."""
import csv
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO, StringIO
import re
from uuid import uuid4

from storage import Conflict

KINDS = ('cost', 'estimate', 'revenue')
CSV_LIMIT = 512_000
CSV_FIELDS = ('day', 'currency', 'kind', 'category', 'amount', 'clicks', 'conversions', 'note')
CATEGORIES = ('domain', 'hosting', 'seo', 'ai', 'content', 'design', 'other')

def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS finance_entries(
        id TEXT PRIMARY KEY, project TEXT NOT NULL, day TEXT NOT NULL, currency TEXT NOT NULL,
        kind TEXT NOT NULL, category TEXT NOT NULL, amount INTEGER NOT NULL,
        clicks INTEGER NOT NULL, conversions INTEGER NOT NULL, note TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS finance_project ON finance_entries(project,day)')
    db.execute('''CREATE TABLE IF NOT EXISTS finance_budgets(
        project TEXT NOT NULL, month TEXT NOT NULL, currency TEXT NOT NULL,
        amount INTEGER, revision INTEGER NOT NULL, PRIMARY KEY(project,month,currency)
    )''')

def integer(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,9}', value or '0'):
        raise ValueError('Клики и конверсии должны быть целыми неотрицательными числами.')
    return int(value or '0')

def money(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,9}(?:[.,][0-9]{1,2})?', value):
        raise ValueError('Проверьте сумму. Допустимо до двух знаков после запятой.')
    return int(Decimal(value.replace(',', '.')) * 100)

def month_value(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-(?:0[1-9]|1[0-2])', value):
        raise ValueError('Выберите месяц.')
    return value

def budget(db, project, raw):
    month = month_value(raw.get('month'))
    currency, expected = raw.get('currency'), raw.get('revision')
    if not isinstance(currency, str) or not re.fullmatch(r'[A-Z]{3}', currency) or type(expected) is not int:
        raise ValueError('Укажите валюту бюджета и обновите отчёт.')
    entered = raw.get('amount')
    amount = None if entered == '' else money(entered)
    if amount == 0:
        raise ValueError('Укажите положительный лимит или оставьте поле пустым, чтобы снять его.')
    db.execute('BEGIN IMMEDIATE')
    prior = db.execute('SELECT amount,revision FROM finance_budgets WHERE project=? AND month=? AND currency=?',
                       (project, month, currency)).fetchone()
    revision = prior['revision'] if prior else 0
    if revision != expected:
        raise Conflict('Бюджет изменился. Обновите отчёт.')
    if (prior['amount'] if prior else None) == amount:
        return {'revision': revision, 'amount': amount}
    db.execute('''INSERT INTO finance_budgets VALUES (?,?,?,?,?) ON CONFLICT(project,month,currency)
        DO UPDATE SET amount=excluded.amount,revision=excluded.revision''',
               (project, month, currency, amount, revision + 1))
    return {'revision': revision + 1, 'amount': amount}

def record(db, project, raw):
    day, currency, kind, category, amount, note = (raw.get(key, '') for key in
                                                   ('day', 'currency', 'kind', 'category', 'amount', 'note'))
    if not all(isinstance(value, str) for value in (day, currency, kind, category, amount, note)):
        raise ValueError('Некорректные поля операции.')
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
        raise ValueError('Укажите дату операции.')
    date.fromisoformat(day)
    currency = currency.strip().upper()
    if (not re.fullmatch(r'[A-Z]{3}', currency) or kind not in KINDS or category not in CATEGORIES or len(note) > 500):
        raise ValueError('Проверьте валюту (например, USD), тип, категорию и сумму.')
    clicks, conversions = integer(raw.get('clicks', '')), integer(raw.get('conversions', ''))
    if kind != 'revenue' and (clicks or conversions):
        raise ValueError('Клики и конверсии указывайте в строках доходов.')
    units = money(amount)
    db.execute('INSERT INTO finance_entries VALUES (?,?,?,?,?,?,?,?,?,?)',
               (uuid4().hex, project, day, currency, kind, category, units, clicks, conversions, note.strip()))

def report(db, project, month, offset=0):
    month = month_value(month)
    if type(offset) is not int or not 0 <= offset <= 1000000:
        raise ValueError('Некорректная страница.')
    where = 'project=? AND day LIKE ?'
    params = (project, month + '-%')
    total = db.execute('SELECT count(*) FROM finance_entries WHERE ' + where, params).fetchone()[0]
    entries = db.execute('SELECT * FROM finance_entries WHERE ' + where +
                         ' ORDER BY day DESC,rowid DESC LIMIT 40 OFFSET ?', (*params, offset))
    totals = []
    for row in db.execute('''SELECT currency,
        sum(CASE WHEN kind='cost' THEN amount ELSE 0 END) AS cost,
        sum(CASE WHEN kind='estimate' THEN amount ELSE 0 END) AS estimate,
        sum(CASE WHEN kind='revenue' THEN amount ELSE 0 END) AS revenue,
        sum(clicks) AS clicks,sum(conversions) AS conversions
        FROM finance_entries WHERE ''' + where + ' GROUP BY currency ORDER BY currency', params):
        item = dict(row)
        item['profit'] = item['revenue'] - item['cost']
        item['roi'] = round(100 * item['profit'] / item['cost'], 2) if item['cost'] else None
        item['epc'] = round(item['revenue'] / item['clicks'] / 100, 4) if item['clicks'] else None
        totals.append(item)
    costs = {item['currency']: item['cost'] for item in totals}
    budgets = []
    for row in db.execute('''SELECT currency,amount,revision FROM finance_budgets
        WHERE project=? AND month=? ORDER BY currency''', (project, month)):
        spent = costs.get(row['currency'], 0)
        remaining = row['amount'] - spent if row['amount'] is not None else None
        budgets.append(dict(row, spent=spent, remaining=remaining))
    today = datetime.now(UTC).date().isoformat()
    actual_costs = [dict(row) for row in db.execute('''SELECT currency,sum(amount) AS lifetime,
        sum(CASE WHEN day=? THEN amount ELSE 0 END) AS today FROM finance_entries
        WHERE project=? AND kind='cost' GROUP BY currency ORDER BY currency''', (today, project))]
    return dict(entries=[dict(row) for row in entries], totals=totals, total=total, budgets=budgets,
                actual_costs=actual_costs, utc_day=today)

def import_csv(db, project, payload):
    try:
        reader = csv.DictReader(StringIO(payload.decode('utf-8-sig'), newline=''), strict=True)
        columns = reader.fieldnames or []
        required = set(CSV_FIELDS[:5])
        if len(columns) != len(set(columns)) or not required.issubset(columns) or set(columns) - set(CSV_FIELDS):
            raise ValueError('Используйте заголовки из выгрузки финансов.')
        imported = 0
        for row in reader:
            if imported >= 2000:
                raise ValueError('Допустимо до 2000 строк за импорт.')
            if None in row or None in row.values():
                raise ValueError(f'Строка {reader.line_num}: неверное число полей.')
            try:
                record(db, project, row)
            except ValueError as exc:
                raise ValueError(f'Строка {reader.line_num}: {exc}') from exc
            imported += 1
    except (UnicodeError, csv.Error) as exc:
        raise ValueError('Ожидается CSV UTF-8 с запятой в роли разделителя.') from exc
    return imported

def export(db, project):
    handle = StringIO(newline='')
    writer = csv.writer(handle)
    keys = CSV_FIELDS
    writer.writerow(keys)
    for row in db.execute('SELECT * FROM finance_entries WHERE project=? ORDER BY day,rowid', (project,)):
        values = dict(row)
        values['amount'] = format(Decimal(row['amount']) / 100, '.2f')
        if values['note'].lstrip().startswith(('=', '+', '-', '@')):
            values['note'] = "'" + values['note']
        writer.writerow([values[key] for key in keys])
    return handle.getvalue().encode('utf-8-sig')


def export_excel(db, project):
    try:
        from xlsxwriter import Workbook
    except ImportError as exc:
        raise ValueError('Для экспорта Excel установите зависимости из requirements-code.txt.') from exc
    result = BytesIO()
    with Workbook(result, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False}) as workbook:
        sheet = workbook.add_worksheet('Операции')
        heading = workbook.add_format({'bold': True, 'bg_color': '#E6EBF7'})
        currency_format = workbook.add_format({'num_format': '0.00'})
        sheet.write_row(0, 0, ('Дата', 'Валюта', 'Тип', 'Категория', 'Сумма', 'Клики', 'Конверсии', 'Примечание'), heading)
        sheet.freeze_panes(1, 0)
        sheet.set_column(0, 3, 15)
        sheet.set_column(4, 4, 15, currency_format)
        sheet.set_column(5, 6, 12)
        sheet.set_column(7, 7, 50)
        count = 0
        for count, row in enumerate(db.execute('SELECT * FROM finance_entries WHERE project=? ORDER BY day,rowid',
                                               (project,)), 1):
            if count >= 1_048_576:
                raise ValueError('Записей слишком много для листа Excel. Используйте CSV.')
            values = [row[key] for key in CSV_FIELDS]
            values[4] = row['amount'] / 100
            sheet.write_row(count, 0, values)
        sheet.autofilter(0, 0, count, len(CSV_FIELDS) - 1)
    return result.getvalue()
