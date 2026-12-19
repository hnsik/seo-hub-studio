"""Track estimated and confirmed AI costs and reserve budget before sending."""
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
import json
import logging
import re
from sqlite3 import Error as SQLiteError
from time import time
from uuid import uuid4

import finance
from storage import Conflict

PROVIDERS = {'openai': 'OpenAI', 'gemini': 'Google Gemini', 'anthropic': 'Anthropic'}
OPERATIONS = {'text': 'Текст', 'alt': 'Описание изображения ALT',
              'image': 'Генерация изображения', 'design': 'Реконструкция дизайна'}
PERIODS = {'day': 'День UTC', 'month': 'Месяц UTC'}
STALE_SECONDS = 15 * 60
MICROS_PER_UNIT = 1_000_000
MICROS_PER_CENT = 10_000
CURRENCY = re.compile(r'[A-Z]{3}')
MODEL = re.compile(r'[A-Za-z0-9_.:-]{1,150}')
DECIMAL = re.compile(r'[0-9]{1,9}(?:[.,][0-9]{1,6})?')
IDENT = re.compile(r'[0-9a-f]{32}')
ACTIVE = ContextVar('active_api_spend', default=None)


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS api_rates(
        provider TEXT NOT NULL, model TEXT NOT NULL, operation TEXT NOT NULL, currency TEXT NOT NULL,
        micros INTEGER, revision INTEGER NOT NULL, PRIMARY KEY(provider,model,operation))''')
    db.execute('''CREATE TABLE IF NOT EXISTS api_limits(
        scope TEXT NOT NULL, subject TEXT NOT NULL, period TEXT NOT NULL, currency TEXT NOT NULL,
        cents INTEGER, revision INTEGER NOT NULL, PRIMARY KEY(scope,subject,period,currency))''')
    db.execute('''CREATE TABLE IF NOT EXISTS api_spend(
        id TEXT PRIMARY KEY, project TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
        operation TEXT NOT NULL, currency TEXT NOT NULL, day TEXT NOT NULL, started INTEGER NOT NULL,
        estimate INTEGER NOT NULL, state TEXT NOT NULL, actual INTEGER
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS api_spend_by_project ON api_spend(project,day,currency)')
    db.execute('CREATE INDEX IF NOT EXISTS api_spend_by_provider ON api_spend(provider,day,currency)')


def utc_day(clock=None):
    return datetime.now(UTC).date() if clock is None else datetime.fromtimestamp(clock, UTC).date()


def money_micros(value):
    if not isinstance(value, str) or not DECIMAL.fullmatch(value):
        raise ValueError('Укажите сумму до шести знаков после запятой.')
    return int(Decimal(value.replace(',', '.')) * MICROS_PER_UNIT)


def currency_code(value):
    if not isinstance(value, str) or not CURRENCY.fullmatch(value):
        raise ValueError('Укажите трёхбуквенный код валюты.')
    return value


def rate_key(raw):
    provider, model, operation = (raw.get(field) for field in ('provider', 'model', 'operation'))
    if (not isinstance(provider, str) or provider not in PROVIDERS
            or not isinstance(operation, str) or operation not in OPERATIONS
            or not isinstance(model, str) or not MODEL.fullmatch(model)):
        raise ValueError('Выберите провайдера, точную модель и тип операции.')
    if provider == 'anthropic' and operation == 'image':
        raise ValueError('Генерация изображений доступна через OpenAI и Gemini.')
    return provider, model, operation


def check_revision(raw, prior):
    expected = prior['revision'] if prior else 0
    if type(raw.get('revision')) is not int or raw['revision'] != expected:
        raise Conflict('Настройка расходов изменилась. Обновите форму.')
    return expected + 1


def set_rate(db, raw):
    key = rate_key(raw)
    currency = currency_code(raw.get('currency'))
    value = raw.get('amount')
    amount = None if value == '' else money_micros(value)
    if amount == 0:
        raise ValueError('Для оценки укажите положительную сумму или оставьте поле пустым.')
    previous = db.execute('SELECT * FROM api_rates WHERE provider=? AND model=? AND operation=?', key).fetchone()
    revision = check_revision(raw, previous)
    db.execute('''INSERT INTO api_rates VALUES (?,?,?,?,?,?)
        ON CONFLICT(provider,model,operation) DO UPDATE SET
            currency=excluded.currency,micros=excluded.micros,revision=excluded.revision''',
               (*key, currency, amount, revision))
    return {'revision': revision}


def set_limit(db, project, raw):
    scope, period, provider = (raw.get(field) for field in ('scope', 'period', 'provider'))
    currency = currency_code(raw.get('currency'))
    if scope not in ('project', 'provider') or not isinstance(period, str) or period not in PERIODS:
        raise ValueError('Выберите область и период лимита.')
    if scope == 'provider' and (not isinstance(provider, str) or provider not in PROVIDERS):
        raise ValueError('Укажите провайдера для общего лимита.')
    subject = project if scope == 'project' else provider
    key = scope, subject, period, currency
    value = raw.get('amount')
    amount = None if value == '' else finance.money(value)
    previous = db.execute('SELECT * FROM api_limits WHERE scope=? AND subject=? AND period=? AND currency=?',
                          key).fetchone()
    revision = check_revision(raw, previous)
    db.execute('''INSERT INTO api_limits VALUES(?,?,?,?,?,?)
        ON CONFLICT(scope,subject,period,currency) DO UPDATE SET cents=excluded.cents,revision=excluded.revision''',
               (*key, amount, revision))
    return {'revision': revision}


def date_range(day, period):
    current = day.isoformat()
    if period == 'day':
        return current, current
    month = current[:7]
    return month + '-01', month + '-31'


def cap_groups(db, project, provider, day):
    groups = defaultdict(dict)
    for row in db.execute('''SELECT scope,period,currency,cents FROM api_limits WHERE cents IS NOT NULL AND
        ((scope='project' AND subject=?) OR (scope='provider' AND subject=?))''', (project, provider)):
        groups[row['scope'], row['period'], 'configured'][row['currency']] = row['cents']
    month = day.isoformat()[:7]
    for row in db.execute('SELECT currency,amount FROM finance_budgets WHERE project=? AND month=? AND amount IS NOT NULL',
                          (project, month)):
        groups['project', 'month', 'ledger'][row['currency']] = row['amount']
    return groups


def used(db, scope, subject, period, currency, day):
    first, last = date_range(day, period)
    where = 'project' if scope == 'project' else 'provider'
    parameters = (subject, currency, first, last)
    total = db.execute(f'''SELECT
        coalesce(sum(CASE WHEN state IN ('reserved','estimated','uncertain') THEN estimate ELSE 0 END),0),
        coalesce(sum(actual),0)
        FROM api_spend WHERE {where}=? AND currency=? AND day BETWEEN ? AND ?''', parameters).fetchone()
    if scope == 'provider':
        return total[0] + total[1] * MICROS_PER_CENT
    actual = db.execute('''SELECT coalesce(sum(amount),0) FROM finance_entries
        WHERE project=? AND currency=? AND day BETWEEN ? AND ? AND kind='cost' ''', parameters).fetchone()[0]
    return total[0] + actual * MICROS_PER_CENT


def workspace_limited(db, day):
    month = day.isoformat()[:7]
    return (db.execute('SELECT 1 FROM api_limits WHERE cents IS NOT NULL LIMIT 1').fetchone()
            or db.execute('SELECT 1 FROM finance_budgets WHERE month=? AND amount IS NOT NULL LIMIT 1',
                          (month,)).fetchone())


def evaluate(db, project, key, day):
    provider, model, operation = key
    if project is None and workspace_limited(db, day):
        raise Conflict('Выберите проект для учёта оплачиваемой операции.')
    groups = cap_groups(db, project, provider, day)
    rate = db.execute('SELECT * FROM api_rates WHERE provider=? AND model=? AND operation=? AND micros IS NOT NULL',
                      key).fetchone()
    if rate is None:
        if groups:
            raise Conflict('Для запроса с бюджетом настройте оценку стоимости модели и операции.')
        return None
    if project is None:
        raise Conflict('Выберите проект для учёта оплачиваемой операции.')
    currency, price = rate['currency'], rate['micros']
    applicable = {}
    for (scope, period, _), amounts in groups.items():
        if currency not in amounts:
            raise Conflict('Добавьте лимит в валюте оценки запроса или измените оценку.')
        ceiling = amounts[currency]
        group = scope, period
        applicable[group] = min(ceiling, applicable.get(group, ceiling))
    for (scope, period), ceiling in applicable.items():
        spent = used(db, scope, project if scope == 'project' else provider, period, currency, day)
        if spent + price > ceiling * MICROS_PER_CENT:
            owner = 'проекта' if scope == 'project' else 'провайдера'
            raise Conflict(f'Недостаточно средств в лимите {owner} за {PERIODS[period].lower().split()[0]}.')
    payload = json.dumps((project, *key, currency, price, rate['revision']), separators=(',', ':')).encode()
    return {'currency': currency, 'micros': price, 'confirmation': sha256(payload).hexdigest()}


def reserve(store, project, key, confirmed, started):
    day = utc_day(started)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        estimate = evaluate(db, project, key, day)
        if estimate is None:
            return None
        if confirmed != estimate['confirmation']:
            raise Conflict('Проверьте актуальную оценку стоимости перед отправкой.')
        ident = uuid4().hex
        db.execute("""INSERT INTO api_spend VALUES(?,?,?,?,?,?,?,?,?,'reserved',NULL)""",
                   (ident, project, *key, estimate['currency'], day.isoformat(), started, estimate['micros']))
    return ident


@contextmanager
def bind(store, project, operation, raw):
    scope = ACTIVE.set((store, project, operation, raw))
    try:
        yield
    finally:
        ACTIVE.reset(scope)


def complete(store, ident, outcome):
    if not ident:
        return
    try:
        with store.connect() as db:
            db.execute("UPDATE api_spend SET state=? WHERE id=? AND state='reserved'", (outcome, ident))
    except SQLiteError:
        logging.getLogger(__name__).error('Could not update API spend reservation')


@contextmanager
def meter(provider):
    scope = ACTIVE.get()
    if scope is None:
        yield
        return
    store, project, operation, raw = scope
    model = raw.get('model')
    key = rate_key(dict(provider=provider, model=model.strip() if isinstance(model, str) else model,
                        operation=operation))
    ident = reserve(store, project, key, raw.get('budget_quote'), int(time()))
    try:
        yield
    except BaseException:
        complete(store, ident, 'uncertain')
        raise
    else:
        complete(store, ident, 'estimated')


def settle(db, project, raw, clock=None):
    date_now = int(time()) if clock is None else clock
    ident = raw.get('event')
    if raw.get('confirmed') is not True or not isinstance(ident, str) or not IDENT.fullmatch(ident):
        raise ValueError('Подтвердите сверку выбранной операции.')
    amount = finance.money(raw.get('actual'))
    row = db.execute('SELECT * FROM api_spend WHERE id=? AND project=?', (ident, project)).fetchone()
    if row is None:
        raise KeyError('Операция выбранного проекта не найдена.')
    if row['state'] == 'settled':
        if row['actual'] != amount:
            raise Conflict('Операция уже сверена с другой суммой.')
        return {'actual': amount}
    if row['state'] == 'reserved' and row['started'] + STALE_SECONDS > date_now:
        raise Conflict('Операция ещё выполняется. Дождитесь результата.')
    if amount:
        finance.record(db, project, dict(day=row['day'], currency=row['currency'], kind='cost', category='ai',
                       amount=raw['actual'], note=f"API · {PROVIDERS[row['provider']]} · {row['model']}"))
    db.execute("UPDATE api_spend SET actual=?,state='settled' WHERE id=?", (amount, ident))
    return {'actual': amount}


def report(db, project, offset=0, clock=None):
    if type(offset) is not int or not 0 <= offset <= 1_000_000:
        raise ValueError('Некорректная страница.')
    current_time = int(time()) if clock is None else clock
    day = utc_day(current_time)
    current = day.isoformat()
    month_first, month_last = date_range(day, 'month')
    rates = [dict(row) for row in db.execute('SELECT * FROM api_rates ORDER BY provider,model,operation')]
    limits = [dict(row) for row in db.execute('''SELECT scope,subject,period,currency,cents,revision FROM api_limits
        WHERE (scope='project' AND subject=?) OR scope='provider' ORDER BY scope,subject,period,currency''', (project,))]
    for row in limits:
        spent = used(db, row['scope'], row['subject'], row['period'], row['currency'], day)
        row['used_micros'] = spent
        row['remaining_micros'] = None if row['cents'] is None else row['cents'] * MICROS_PER_CENT - spent
    totals = [dict(row) for row in db.execute('''SELECT provider,currency,
        coalesce(sum(actual),0) AS actual_month_cents,
        coalesce(sum(CASE WHEN day=? THEN actual END),0) AS actual_today_cents,
        coalesce(sum(CASE WHEN actual IS NULL THEN estimate ELSE 0 END),0) AS pending_micros
        FROM api_spend WHERE project=? AND day BETWEEN ? AND ?
        GROUP BY provider,currency ORDER BY provider,currency''', (current, project, month_first, month_last))]
    events = []
    for row in db.execute('''SELECT * FROM api_spend WHERE project=? ORDER BY started DESC,rowid DESC LIMIT 40 OFFSET ?''',
                          (project, offset)):
        event = dict(row)
        event['settle_allowed'] = row['state'] in ('estimated', 'uncertain') or (
            row['state'] == 'reserved' and row['started'] + STALE_SECONDS <= current_time)
        events.append(event)
    return dict(utc_day=current, rates=rates, limits=limits, totals=totals, events=events,
                providers=PROVIDERS, operations=OPERATIONS, periods=PERIODS,
                total=db.execute('SELECT count(*) FROM api_spend WHERE project=?', (project,)).fetchone()[0])
