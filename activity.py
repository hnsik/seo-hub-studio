"""Local journal for committed project revisions and user comments."""
from datetime import UTC, datetime
import re

PAGE_SIZE = 40


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS project_activity(
        project TEXT NOT NULL, revision INTEGER NOT NULL, action TEXT NOT NULL, occurred TEXT NOT NULL,
        PRIMARY KEY(project,revision)
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS activity_recent ON project_activity(occurred DESC)')
    db.execute('''CREATE TABLE IF NOT EXISTS revision_comments(
        id INTEGER PRIMARY KEY, project TEXT NOT NULL, revision INTEGER NOT NULL,
        text TEXT NOT NULL, occurred TEXT NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS comments_revision ON revision_comments(project,revision,id)')


def backfill(db):
    db.execute("""INSERT OR IGNORE INTO project_activity
                  SELECT project,revision,'saved',updated FROM history""")
    db.execute("""INSERT OR IGNORE INTO project_activity
                  SELECT id,revision,'saved',updated FROM projects""")


def record(db, project, revision, action, occurred):
    db.execute('INSERT INTO project_activity VALUES (?,?,?,?)', (project, revision, action, occurred))


def listing(db, project, offset):
    if (not isinstance(project, str) or (project and not re.fullmatch(r'[a-f0-9]{32}', project))
        or type(offset) is not int or not 0 <= offset <= 1_000_000):
        raise ValueError('Проверьте фильтры журнала.')
    clause = ' WHERE a.project=?' if project else ''
    params = (project,) if project else ()
    source = ' FROM project_activity AS a JOIN projects AS p ON p.id=a.project' + clause
    total = db.execute('SELECT count(*)' + source, params).fetchone()[0]
    rows = db.execute('SELECT a.*,p.name' + source + ' ORDER BY occurred DESC,a.project,revision DESC LIMIT ? OFFSET ?',
                      (*params, PAGE_SIZE, offset))
    return dict(total=total, entries=[dict(row) for row in rows])


def revision_info(db, project, revision):
    if (not isinstance(project, str) or not re.fullmatch(r'[a-f0-9]{32}', project)
        or type(revision) is not int or not 1 <= revision < 10**18):
        raise ValueError('Выберите сохранённую версию.')
    exists = db.execute('''SELECT 1 FROM projects WHERE id=? AND revision=?
                          UNION ALL SELECT 1 FROM history WHERE project=? AND revision=?''',
                        (project, revision, project, revision)).fetchone()
    if not exists:
        raise KeyError('Версия не найдена.')
    rows = db.execute('''SELECT text,occurred FROM revision_comments
                         WHERE project=? AND revision=? ORDER BY id DESC LIMIT 50''', (project, revision))
    return [dict(row) for row in rows]


def comment(db, project, revision, text):
    if not isinstance(text, str) or not text.strip() or len(text) > 500:
        raise ValueError('Введите комментарий длиной до 500 символов.')
    revision_info(db, project, revision)
    db.execute('INSERT INTO revision_comments (project,revision,text,occurred) VALUES (?,?,?,?)',
               (project, revision, text.strip(), datetime.now(UTC).isoformat()))
    return revision_info(db, project, revision)
