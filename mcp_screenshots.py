"""One bounded local capture worker per MCP process. No persistent images or arbitrary URLs."""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import monotonic
from uuid import uuid4

from render import page_data
from site_screenshots import PROFILES, take_project


class Screenshots:
    def __init__(self, assets):
        self.assets = assets
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='studio-preview')
        self.lock = Lock()
        self.jobs = {}

    def _prune(self):
        for ident, job in list(self.jobs.items()):
            if job['future'].done() and monotonic() - job['created'] >= 600:
                del self.jobs[ident]

    def start(self, project, slug, width):
        page_data(project, slug)
        if width not in PROFILES:
            raise ValueError('Неизвестный размер окна.')
        with self.lock:
            self._prune()
            if sum(not row['future'].done() for row in self.jobs.values()) >= 3:
                raise ValueError('В очереди уже три снимка.')
            if len(self.jobs) >= 6:
                oldest = next(k for k, v in self.jobs.items() if v['future'].done())
                del self.jobs[oldest]
            ident = 'shot-'+uuid4().hex
            self.jobs[ident] = dict(project=project['id'], revision=project['revision'], width=width,
                                    height=PROFILES[width], created=monotonic(), cancelled=False,
                                    future=self.worker.submit(take_project, project, self.assets, slug, width))
        return dict(task_id=ident, status='queued', revision=project['revision'])

    def status(self, project_id, task_id, cancel=False):
        with self.lock:
            self._prune()
            row = self.jobs.get(task_id)
            if not row or row['project'] != project_id:
                raise KeyError('Снимок недоступен в этом проекте или сеансе.')
            future = row['future']
            result = {key: row[key] for key in ('revision', 'width', 'height')}
            result['task_id'] = task_id
            if cancel:
                # A running browser finishes its isolated cleanup, but its output is no longer served.
                future.cancel()
                row['cancelled'] = True
            if row['cancelled']:
                return dict(result, status='cancelled')
            if not future.done():
                return dict(result, status='running' if future.running() else 'queued')
            try:
                png = future.result()
            except ValueError as exc:
                return dict(result, status='failed', error=str(exc))
            except Exception:
                return dict(result, status='failed', error='Не удалось подготовить снимок.')
            if len(png) * 3 > 5 * 1024 * 1024 * 4:
                return dict(result, status='failed', error='Размер снимка превышает 5 МиБ.')
            return dict(result, status='ready', mime='image/png', data=png)
