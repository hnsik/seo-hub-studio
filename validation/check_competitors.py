"""Two rounds of fifty sites with a restart, scoped reports and image retention."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import make_server
import competitor_studies as studies
import competitors

urls = [f'https://trail{i}.example/route' for i in range(50)]


def fetch(url, observation):
    observation.update(status=200, headers_ms=11)
    return f'<title>{url}</title><h1>Trail {cycle}</h1><p>Walk by the sea.</p>', url


with TemporaryDirectory() as folder, patch('competitors.fetch_html', side_effect=fetch) as remote:
    for cycle in (1, 2):
        with make_server(folder) as app:
            store = app.store
            project = store.get(store.list()[0]['id'])
            ident = project['id']
            with store.connect() as db:
                study = studies.create(db, project, dict(revision=project['revision'], urls=urls))
            for url in urls[:23]:
                studies.step(store, ident, dict(study=study['id'], url=url))
        with make_server(folder) as app:
            store = app.store
            with store.connect() as db:
                stored = studies.load(db, ident, study['id'])
                assert sum(row['state'] == 'ok' for row in stored['rows']) == 23
            for url in urls[23:]:
                result = studies.step(store, ident, dict(study=study['id'], url=url))
            assert all(row['status'] == 200 and row['has_previous'] == (cycle == 2) for row in result['rows'])
            if cycle == 2:
                assert all(row['changed'] == ['Заголовки', 'Текст'] for row in result['rows'])
            else:
                first = result['rows'][0]['snapshot']
    assert remote.call_count == 100
    with store.connect() as db:
        assert len(competitors.reference_summary(db, ident)) == 50
        assert len(studies.listing(db, ident)) == 2
        db.execute('INSERT INTO competitor_images VALUES (?,?)', (first, b'fixture'))
        competitors.store_snapshot(db, ident, urls[0], dict(input='html', public=competitors.summarize('<h1>Saved</h1>', urls[0])))
        assert db.execute('SELECT count(*) FROM competitor_snapshots WHERE project_id=?', (ident,)).fetchone()[0] == 100
        assert not db.execute('SELECT snapshot FROM competitor_images WHERE snapshot=?', (first,)).fetchone()
    assert store.get(ident) == project
print('50 sites twice, two mid-study restarts, 50 comparisons, 100 retained snapshots, expired image removed.')
