"""Local, evidence-based review of a batch of search queries."""
import json
from datetime import UTC, datetime

from geo_countries import ALPHA3
from keywords import intent_signals, tokens
from storage import Conflict

TOPICS = {'unknown', 'allowed', 'restricted'}


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS intent_reviews(
               project TEXT PRIMARY KEY, revision INTEGER NOT NULL, body TEXT NOT NULL)''')


def saved(db, ident):
    row = db.execute('SELECT body FROM intent_reviews WHERE project=?', (ident,)).fetchone()
    return json.loads(row[0]) if row else None


def analyze(raw):
    country, topic = raw.get('country'), raw.get('topic')
    queries = raw.get('queries')
    if not isinstance(country, str) or country not in ALPHA3 or not isinstance(topic, str) or topic not in TOPICS:
        raise ValueError('Укажите страну и допустимость тематики для неё.')
    if not isinstance(queries, list) or not 1 <= len(queries) <= 100:
        raise ValueError('Введите от 1 до 100 запросов, по одному на строку.')
    rows = []
    seen = set()
    for query in queries:
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 500:
            raise ValueError('Каждый запрос должен содержать от 1 до 500 символов.')
        query = query.strip()
        words = tokens(query)
        if not words:
            raise ValueError('В каждом запросе должно быть хотя бы одно слово или число.')
        question = query.endswith(('?', '？', '؟'))
        key = (tuple(words), question)
        if key in seen:
            continue
        seen.add(key)
        signals = intent_signals(words, question)
        has_commercial = 'commercial' in signals
        kinds = list(signals)
        if has_commercial and topic != 'allowed':
            kinds.remove('commercial')
        rows.append(dict(query=query, kind='mixed' if len(kinds) > 1 else kinds[0] if kinds else 'unknown',
                         signals=signals, commercial_held=has_commercial and topic != 'allowed'))
    return dict(country=country, topic=topic, rows=rows)


def save(db, ident, raw):
    result = analyze(raw)
    revision = raw.get('revision')
    if type(revision) is not int or revision < 0:
        raise ValueError('Обновите сохранённый отчёт.')
    result.update(revision=revision + 1, saved=datetime.now(UTC).isoformat())
    body = json.dumps(result, ensure_ascii=False)
    if revision == 0:
        cursor = db.execute('INSERT OR IGNORE INTO intent_reviews VALUES (?,1,?)', (ident, body))
    else:
        cursor = db.execute('UPDATE intent_reviews SET body=?, revision=revision+1 WHERE project=? AND revision=?',
                            (body, ident, revision))
    if not cursor.rowcount:
        raise Conflict('Другой редактор сохранил отчёт. Откройте его заново.')
    return result
