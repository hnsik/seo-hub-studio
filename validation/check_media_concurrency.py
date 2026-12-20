"""Exercise a real resource budget across restarts and two simultaneous resume requests."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import make_server
import link_checks
from presets import block, project
from storage import Conflict
from validation.check_video_inventory import padded_sample, require


def exercise(folder):
    source = (ROOT / 'tests/fixtures/background-sample.mp4').read_bytes()
    with make_server(folder) as server:
        store = server.store
        names = [padded_sample(store.assets, source, i) for i in range(37)]
        items = [block('video', 'Video', image=name) for name in names]
        site = store.create(project('Large', '', '#334455', '#334455', items))
        request = dict(projects=[dict(id=site['id'], revision=site['revision'])])
        result = link_checks.run(store, request)
        require(result['projects'][0]['resources']['remaining'] == 20, 'First pass')
        request.update(resume=result['resume'])

    with make_server(folder) as server:
        barrier = Barrier(2)
        inventory = link_checks.inventory

        def simultaneous(*args):
            # Both requests must have loaded the very same saved session before either proceeds.
            barrier.wait(timeout=30)
            return inventory(*args)

        def resume():
            try:
                return link_checks.run(server.store, request)
            except Conflict:
                return None

        with patch.object(link_checks, 'inventory', simultaneous), ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(resume) for _ in range(2)]
            outcomes = [job.result() for job in futures]
        require(outcomes.count(None) == 1, 'Only one resume should succeed')
        result = next(filter(None, outcomes))
        require(result['projects'][0]['resources']['remaining'] == 3, 'Concurrent pass')
        request.update(resume=result['resume'])

    with make_server(folder) as server:
        result = link_checks.run(server.store, request)
        require(not result['resume'] and not result['projects'][0]['finding_count'], 'Last pass')
        with server.store.connect() as db:
            reports = link_checks.history(db, site['id'])
            require([r['resources']['remaining'] for r in reports] == [0, 3, 20], 'Duplicate or lost report')
            require(db.execute('SELECT count(*) FROM link_check_sessions').fetchone()[0] == 0, 'Stale token')
    print('555 MiB, 37 MP4 files, three passes, two restarts. One concurrent commit and one conflict.')


if __name__ == '__main__':
    with TemporaryDirectory() as temp:
        exercise(temp)
