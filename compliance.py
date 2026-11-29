"""Country-specific editorial reviews and material restrictions on automatic publishing."""
from datetime import UTC, date, datetime

from hashlib import sha256

from importer import Document, fetch_html
from geo_countries import ALPHA3
from link_manager import locations
from render import external, media_names
from storage import Conflict

CATEGORIES = {
    'law': 'Законодательство целевой страны', 'age': 'Возрастные ограничения',
    'advertising': 'Правила рекламы', 'affiliate': 'Раскрытие партнёрских отношений',
    'privacy': 'Конфиденциальность', 'licensing': 'Лицензирование материалов',
    'trademarks': 'Торговые марки', 'hosting': 'Условия хостинга', 'search': 'Правила поисковых систем',
}
STATUSES = {'allowed': 'Разрешено по имеющимся данным', 'review': 'Требуется дополнительная проверка',
            'restricted': 'Обнаружены ограничения', 'unknown': 'Недостаточно данных'}
SOURCES = {
    'trademarks': [('WIPO Global Brand Database', 'https://branddb.wipo.int/')],
    'search': [('Google Search Essentials', 'https://developers.google.com/search/docs/essentials'),
               ('Bing Webmaster Guidelines', 'https://www.bing.com/webmasters/guidelines')],
    'hosting': [('GitHub Pages', 'https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits'),
                ('Vercel', 'https://vercel.com/legal/acceptable-use-policy'),
                ('Cloudflare', 'https://www.cloudflare.com/terms/')],
}
UK_SOURCES = {
    'law': [('UK legislation', 'https://www.legislation.gov.uk/')],
    'advertising': [('CAP Code', 'https://www.asa.org.uk/codes-and-rulings/advertising-codes/non-broadcast-code.html')],
    'privacy': [('ICO', 'https://ico.org.uk/for-organisations/')],
    'age': [('Gambling Commission', 'https://www.gamblingcommission.gov.uk/')],
}
LATEST = '''NOT EXISTS (SELECT 1 FROM compliance_reviews n WHERE n.project=r.project AND
            n.country=r.country AND n.category=r.category AND n.version>r.version)'''


class Restricted(ValueError):
    pass


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS compliance_reviews(
        project TEXT NOT NULL, country TEXT NOT NULL, category TEXT NOT NULL, version INTEGER NOT NULL,
        status TEXT NOT NULL, hold INTEGER NOT NULL, source TEXT NOT NULL, note TEXT NOT NULL,
        checked TEXT NOT NULL, recorded TEXT NOT NULL, project_revision INTEGER NOT NULL,
        PRIMARY KEY(project,country,category,version))''')


    db.execute('''CREATE TABLE IF NOT EXISTS compliance_sources(
        project TEXT NOT NULL, country TEXT NOT NULL, category TEXT NOT NULL, version INTEGER NOT NULL,
        baseline TEXT NOT NULL, latest TEXT NOT NULL, observed TEXT NOT NULL, final_url TEXT NOT NULL,
        PRIMARY KEY(project,country,category,version))''')


def check_source(store, ident, raw):
    country = country_code(raw.get('country'))
    category, version = raw.get('category'), raw.get('version')
    if not isinstance(category, str) or category not in CATEGORIES or type(version) is not int:
        raise ValueError('Выберите сохранённую проверку.')
    key = (ident, country, category, version)
    with store.connect() as db:
        review = db.execute('''SELECT source FROM compliance_reviews r WHERE project=? AND country=?
            AND category=? AND version=? AND ''' + LATEST, key).fetchone()
    if not review or not review['source']:
        raise ValueError('У сохранённой проверки должен быть актуальный источник.')
    # Fetch outside the write transaction. Only the selected public document is read.
    html, final_url = fetch_html(review['source'])
    document = Document()
    document.feed(html)
    document.close()
    document.finish()
    visible = ' '.join(' '.join(value.split()) for _, value in document.rows if value.strip())
    if not visible:
        raise ValueError('В документе не найден текст для сравнения.')
    digest = sha256(visible.encode()).hexdigest()
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current = db.execute('''SELECT MAX(version) FROM compliance_reviews
                             WHERE project=? AND country=? AND category=?''', key[:3]).fetchone()[0]
        if current != version:
            raise Conflict('Проверка обновилась во время загрузки источника.')
        db.execute('''INSERT INTO compliance_sources VALUES (?,?,?,?,?,?,?,?)
           ON CONFLICT(project,country,category,version) DO UPDATE SET latest=excluded.latest,
            observed=excluded.observed, final_url=excluded.final_url''',
                   (*key, digest, digest, datetime.now(UTC).isoformat(), final_url))
        return dict(db.execute('''SELECT baseline<>latest AS changed,observed,final_url FROM compliance_sources
                    WHERE project=? AND country=? AND category=? AND version=?''', key).fetchone())


def country_code(value):
    if not isinstance(value, str) or value not in ALPHA3:
        raise ValueError('Выберите страну проверки.')
    return value


def blocking(db, ident):
    return [dict(row) for row in db.execute(f'''SELECT country,category FROM compliance_reviews r
                WHERE project=? AND hold=1 AND {LATEST} ORDER BY country,category''', (ident,))]


def index(db, ident):
    rows = db.execute('''SELECT country,MAX(recorded) AS latest FROM compliance_reviews
                      WHERE project=? GROUP BY country ORDER BY latest DESC''', (ident,))
    return dict(countries=[row['country'] for row in rows], holds=blocking(db, ident))


def allow_automatic(db, ident):
    holds = blocking(db, ident)
    if holds:
        areas = ', '.join(row['country'] + ' · ' + CATEGORIES[row['category']] for row in holds[:3])
        raise Restricted('Автоматическая публикация остановлена. Проверьте ограничения: ' + areas + '.')


def observations(db, project):
    pages = [project, *project.get('pages', [])]

    def blocks(kind):
        return sum(any(b['kind'] == kind and (b['title'].strip() or b['body'].strip())
                       for b in page['blocks']) for page in pages)

    names = media_names(project)
    recorded = {r[0] for r in db.execute("SELECT filename FROM media_metadata WHERE trim(rights)!=''")}
    return {'age': f'Страниц с блоком возрастного ограничения: {blocks("age_restriction")} из {len(pages)}.',
            'affiliate': f'Страниц с блоком партнёрского раскрытия: {blocks("affiliate_disclosure")} из {len(pages)}.',
            'privacy': f'Страниц с блоком правовых ссылок: {blocks("legal_links")} из {len(pages)}.',
            'advertising': f'Внешних ссылок в редактируемых блоках: {sum(bool(external(url)) for *_, url in locations(project))}.',
            'licensing': f'Файлов проекта с записью о правах в медиатеке: {len(names & recorded)} из {len(names)}.'}


def overview(db, project, country):
    country_code(country)
    rows = {r['category']: dict(r) for r in db.execute(
        f'SELECT * FROM compliance_reviews r WHERE project=? AND country=? AND {LATEST}', (project['id'], country))}
    for category, row in rows.items():
        check = db.execute('''SELECT baseline<>latest AS changed,observed,final_url FROM compliance_sources
                           WHERE project=? AND country=? AND category=? AND version=?''',
                           (project['id'], country, category, row['version'])).fetchone()
        row['source_check'] = dict(check) if check else None
    signals = observations(db, project)
    sources = {**SOURCES, **(UK_SOURCES if country == 'GB' else {})}
    return dict(country=country, project_revision=project['revision'], statuses=STATUSES,
                categories=[dict(key=k, title=title, review=rows.get(k), observation=signals.get(k),
                                 references=sources.get(k, ())) for k, title in CATEGORIES.items()],
                holds=blocking(db, project['id']))


def history(db, ident, country, category):
    country_code(country)
    if not isinstance(category, str) or category not in CATEGORIES:
        raise ValueError('Выберите область проверки.')
    return [dict(row) for row in db.execute('''SELECT * FROM compliance_reviews
            WHERE project=? AND country=? AND category=? ORDER BY version DESC LIMIT 30''', (ident, country, category))]


def record(db, ident, raw):
    country, category, status = country_code(raw.get('country')), raw.get('category'), raw.get('status')
    if not isinstance(category, str) or category not in CATEGORIES or not isinstance(status, str) or status not in STATUSES:
        raise ValueError('Выберите область и результат проверки.')
    checked, source, note = (raw.get(k, '') for k in ('checked', 'source', 'note'))
    try:
        day = date.fromisoformat(checked)
    except (TypeError, ValueError):
        day = None
    if day is None or day.isoformat() != checked or day > date.today():
        raise ValueError('Укажите дату проведённой проверки.')
    if (not isinstance(source, str) or len(source) > 1500 or source and not external(source)
            or status in {'allowed', 'restricted'} and not source):
        raise ValueError('Для вывода укажите HTTP(S)-адрес источника.')
    if not isinstance(note, str) or not 1 <= len(note.strip()) <= 1500:
        raise ValueError('Запишите основание вывода длиной до 1500 символов.')
    material, resolved = raw.get('material', False), raw.get('resolved', False)
    if type(material) is not bool or type(resolved) is not bool or material and (status != 'restricted' or resolved):
        raise ValueError('Существенным можно отметить обнаруженное ограничение.')
    project = db.execute('SELECT revision FROM projects WHERE id=?', (ident,)).fetchone()
    if not project:
        raise KeyError('Проект не найден.')
    if type(raw.get('project_revision')) is not int or raw['project_revision'] != project[0]:
        raise Conflict('Проект изменился. Заново откройте его проверку.')
    prior = db.execute('''SELECT version,hold,checked FROM compliance_reviews WHERE project=? AND country=?
                          AND category=? ORDER BY version DESC LIMIT 1''', (ident, country, category)).fetchone()
    version = prior['version'] if prior else 0
    if type(raw.get('version')) is not int or version != raw['version']:
        raise Conflict('Запись изменена в другом окне. Заново откройте проверку.')
    if prior and checked < prior['checked']:
        raise ValueError('Дата новой проверки должна быть не раньше последней.')
    hold = bool(prior and prior['hold'])
    if resolved and (not hold or status not in {'allowed', 'restricted'} or not source):
        raise ValueError('Для снятия ограничения требуется повторная проверка с источником и выводом.')
    db.execute('INSERT INTO compliance_reviews VALUES (?,?,?,?,?,?,?,?,?,?,?)',
               (ident, country, category, version + 1, status, int(material or (hold and not resolved)), source,
                note.strip(), checked, datetime.now(UTC).isoformat(), project[0]))
