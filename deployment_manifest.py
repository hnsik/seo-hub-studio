"""Expected published paths and revision markers for hosted HTML."""
from hashlib import sha256
import json

META_NAME = 'seo-hub-studio-revision'


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS deployment_manifests(
        provider TEXT NOT NULL, deployment TEXT NOT NULL, body TEXT NOT NULL,
        PRIMARY KEY(provider,deployment)
    )''')


def pages(project, *, markers=False):
    paths = ['/'] + ['/' + page['slug'] + '.html' for page in project.get('pages', []) if page['slug'] != '404']
    if markers and project.get('id') and type(project.get('revision')) is int:
        return [dict(path=path, marker=sha256(
            f'{project["id"]}/{project["revision"]}{path}'.encode()).hexdigest()) for path in paths]
    return [dict(path=path) for path in paths]


def mark(files, project):
    for row in pages(project, markers=True):
        if 'marker' in row:
            filename = row['path'][1:] or 'index.html'
            tag = f'<meta name="{META_NAME}" content="{row["marker"]}">'.encode()
            files[filename] = files[filename].replace(b'</head>', tag + b'</head>', 1)
    return files


def record(db, provider, deployment, project):
    db.execute('INSERT INTO deployment_manifests VALUES (?,?,?)',
               (provider, deployment, json.dumps(pages(project, markers=True))))


def load(db, provider, deployment):
    row = db.execute('SELECT body FROM deployment_manifests WHERE provider=? AND deployment=?',
                     (provider, deployment)).fetchone()
    return json.loads(row['body']) if row else None
