"""Exercise layout evidence, 17 URL study, domain history and transfer in a clean profile."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import make_server
import competitor_evidence
import competitor_studies
import competitors
import domain_archive
import domain_evidence
import reference_analysis
from profile_archive import restore_archive, write_archive

HTML = '''<html><head><style>
body{font:16px sans-serif;margin:0;background:#ddf}
button{height:52px;width:92px;font:16px sans-serif}
@media(max-width:500px){button{width:31px;height:32px}p{font-size:11px;width:771px}h2{display:none}}
</style></head><body><header><h1>Map</h1><h2>Walk</h2></header>
<p>Sample text</p><button>Map</button><a href="/guide">Trail guide</a></body></html>'''


def fetch(address, observation):
    observation.update(status=200,headers_ms=100)
    return HTML, address


def review(store, project, study, image_id):
    with store.connect() as db:
        data = reference_analysis.compare(db, project, dict(study=study))
        assert data['summary']['total'] == 17 and data['summary']['blocks']['header'] == 17
        assert data['summary']['hosting'] == {'Vercel':1}
        raw = competitor_evidence.image(db, project, image_id)
        png = competitors.detail(db, project, image_id)['image']
        phone, tablet, desktop = png['profiles']
        assert phone['overflow'] > 300 and phone['small_targets'] >= 1 and phone['small'] == 1
        assert tablet['overflow'] == desktop['overflow'] == 0
        assert phone['hidden_headings'] == 1 and desktop['hidden_headings'] == 0
        assert len(domain_evidence.names(db, project)) == 1
        history = domain_evidence.timeline(db, project, dict(name='trails.example',marks='Trails'))
        assert len(history['rows']) == 16 and history['matches'][0]['kind'] == 'exact'
        return data, history, raw, png


with TemporaryDirectory() as work, patch('competitors.fetch_html',side_effect=fetch) as network:
    root = Path(work)
    with make_server(root/'profile') as server:
        store = server.store
        project = store.get(store.list()[0]['id'])
        ident = project['id']
        with store.connect() as db:
            study = competitor_studies.create(db, project, dict(revision=project['revision'],
                                                 urls=list(reference_analysis.REFERENCES)))
        for row in study['rows']:
            competitor_studies.step(store, ident, dict(study=study['id'],url=row['url']))
        address, report = competitors.capture(project, store.assets,
            dict(url='https://trails.example/',width=390),HTML.encode())
        with store.connect() as db:
            image_id = competitors.store_snapshot(db, ident, address, report)['snapshot']
            for year in range(2001, 2017):
                domain_evidence.remember(db,ident,'capture',dict(name='trails.example',status='found',
                    at=domain_archive.capture_time(str(year)+'0101000000'),title='Walk ' + str(year),
                    terms=['hiking','map','trail'],link_hosts=[],outbound=year-2000))
        baseline = review(store, ident, study['id'], image_id)
        archive = root/'archive.zip'
        write_archive(store.root,archive)
    with make_server(restore_archive(root,archive)) as copy:
        assert review(copy.store, ident, study['id'], image_id) == baseline
        assert copy.store.get(ident) == project
    assert network.call_count == 17
print('17 fixture sites, 3 Chromium widths, PNG, 16 dated records and all results verified across ZIP transfer.')
