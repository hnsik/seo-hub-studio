"""Translate committed local observations into private Telegram queue entries."""
from hashlib import sha256
import json

CATEGORIES = {
    'site': 'Сайт недоступен',
    'domain': 'Срок регистрации домена',
    'tls': 'Ошибка HTTPS',
    'dns': 'Ошибка DNS',
    'index': 'Ошибка индексации',
    'rank': 'Существенное изменение позиции',
    'links': 'Обнаружены битые ссылки',
    'research': 'Исследование сохранено',
    'quota': 'Исчерпана квота API',
    'budget': 'Достигнут месячный бюджет проекта',
    'publish_error': 'Ошибка публикации',
    'publish_ok': 'Публикация завершена',
    'version': 'Доступна новая версия SEO Hub Studio',
}


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS telegram_observations(
        category TEXT NOT NULL, scope TEXT NOT NULL, state TEXT NOT NULL,
        PRIMARY KEY(category,scope))''')


def enabled(db, category):
    return db.execute('''SELECT 1 FROM telegram_settings WHERE id=1 AND enabled=1 AND EXISTS
        (SELECT 1 FROM json_each(telegram_settings.categories) WHERE value=?)''', (category,)).fetchone() is not None


def emit(db, category, project=None, *, now=None):
    db.execute("""INSERT INTO telegram_queue(category,project,created,generation)
        SELECT ?,?,coalesce(?,unixepoch()),generation FROM telegram_settings
        WHERE id=1 AND enabled=1 AND EXISTS
            (SELECT 1 FROM json_each(telegram_settings.categories) WHERE value=?)""",
               (category, project, now, category))


def observe(db, category, scope, state, project=None, *, now=None):
    identity = sha256(json.dumps(scope, ensure_ascii=True).encode()).hexdigest()
    previous = db.execute('SELECT state FROM telegram_observations WHERE category=? AND scope=?',
                          (category, identity)).fetchone()
    if previous and previous['state'] == state:
        return
    db.execute('''INSERT INTO telegram_observations VALUES (?,?,?)
        ON CONFLICT(category,scope) DO UPDATE SET state=excluded.state''', (category, identity, state))
    if state:
        emit(db, category, project, now=now)


def observe_dns(db, project, report):
    if not enabled(db, 'dns'):
        return
    comparison = report.get('comparison') or {}
    if comparison.get('state') == 'different' or report['connection'] == 'no_address':
        state = 'different'
    elif report['connection'] == 'unknown' and any(row['state'] == 'dns_error' and row['type'] in ('A', 'AAAA')
                                                   for row in report['checks']):
        state = 'error'
    elif report['connection'] == 'address' and comparison.get('state') != 'unknown':
        state = ''
    else:
        return
    observe(db, 'dns', (project, report['name']), state, project)


def create_triggers(db):
    # Every source and SQL fragment below is part of the local schema.
    def queue(category, project):
        return f"""INSERT INTO telegram_queue(category,project,created,generation)
            SELECT '{category}',{project},unixepoch(),generation FROM telegram_settings
            WHERE id=1 AND enabled=1 AND EXISTS
                (SELECT 1 FROM json_each(telegram_settings.categories) WHERE value='{category}');"""

    def transition(table, label, event, condition, category, project):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS telegram_{table}_{label}
            AFTER {event} ON {table} WHEN {condition}
            BEGIN {queue(category, project)} END""")

    providers = (
        ('publications', 'studio_id', 'status', "'READY'", "'ERROR','CANCELED'", '1'),
        ('cf_deployments', 'studio_id', 'status', "'SUCCESS'", "'FAILURE','CANCELED'", "NEW.mode='preview'"),
        ('cf_production_operations', 'studio_id', 'stage', "'active'", "'failed'", '1'),
        ('github_page_jobs', 'studio_id', 'build', "'built'", "'errored'", '1'),
        ('sftp_publications', 'project_id', 'stage', "'published'", "'failed'", '1'),
    )
    for table, project, field, ok, failed, eligible in providers:
        for category, values in (('publish_ok', ok), ('publish_error', failed)):
            condition = f'NEW.{field} IN ({values}) AND ({eligible})'
            if table in ('publications', 'cf_deployments', 'sftp_publications'):
                transition(table, category + '_insert', 'INSERT', condition, category, 'NEW.' + project)
            transition(table, category + '_update', f'UPDATE OF {field}',
                       f'{condition} AND OLD.{field} IS NOT NEW.{field}', category, 'NEW.' + project)
    # A failed Pages submission has no build status.
    transition('github_page_jobs', 'failed_submit', 'UPDATE OF stage',
               "NEW.stage='failed' AND OLD.stage IS NOT NEW.stage", 'publish_error', 'NEW.studio_id')
    transition('research', 'saved', 'INSERT', '1', 'research', 'NULL')

    def expenses(project, month, currency):
        return f"""(SELECT coalesce(sum(amount),0) FROM finance_entries WHERE project={project}
            AND day BETWEEN {month}||'-01' AND {month}||'-31' AND currency={currency} AND kind='cost')"""

    total = expenses('NEW.project', 'b.month', 'NEW.currency')
    transition('finance_entries', 'budget_crossed', 'INSERT', f"""NEW.kind='cost' AND NEW.amount>0 AND EXISTS (
        SELECT 1 FROM finance_budgets b WHERE b.project=NEW.project AND b.month=substr(NEW.day,1,7)
          AND b.currency=NEW.currency AND b.amount BETWEEN {total}-NEW.amount+1 AND {total})""",
               'budget', 'NEW.project')
    reached = 'NEW.amount <= ' + expenses('NEW.project', 'NEW.month', 'NEW.currency')
    transition('finance_budgets', 'reached_insert', 'INSERT', reached, 'budget', 'NEW.project')
    transition('finance_budgets', 'reached_update', 'UPDATE OF amount',
               f'{reached} AND NEW.amount IS NOT OLD.amount', 'budget', 'NEW.project')

    def report(table, category, issue, key=None):
        scope = f"AND json_extract(body,'$.{key}')=json_extract(NEW.body,'$.{key}')" if key else ''
        previous = f"""(SELECT {issue.format(body='body')} FROM {table}
            WHERE project_id=NEW.project_id AND rowid<>NEW.rowid {scope} ORDER BY rowid DESC LIMIT 1)"""
        transition(table, category, 'INSERT',
                   f"({issue.format(body='NEW.body')}) AND NOT coalesce({previous},0)",
                   category, 'NEW.project_id')

    http = "json_extract({body},'$.http')"
    error = "coalesce(json_extract({body},'$.error'),'')<>''"
    # A non-HTML response or blocked request is not a confirmed site outage.
    report('health_reports', 'site',
           f"{http} IN (404,410) OR {http} BETWEEN 500 AND 599 OR ({http} IS NULL AND {error})", 'requested')
    report('health_reports', 'tls',
           """json_extract({body},'$.tls_failed')=1 OR EXISTS (SELECT 1 FROM json_each({body},'$.tls')
               WHERE json_extract(value,'$.state') NOT IN ('valid','http'))""", 'requested')
    report('index_reports', 'index', "json_extract({body},'$.report.verdict')='FAIL'", 'url')
    report('link_check_reports', 'links', "json_extract({body},'$.counts.broken')>0")
