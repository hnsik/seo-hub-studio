"""Create isolated local trials and portable two-variant sites from Studio revisions."""
from datetime import UTC, datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from urllib.parse import urlsplit
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import experiments
from experiment_runtime import Experiment, local_server
from render import WEB, canonical, site_files
from storage import Conflict, clean


def prepare(store, data):
    plan = experiments.settings(data)
    plan['trial'] = uuid4().hex
    with store.connect() as db:
        db.execute('BEGIN')
        plan.update(experiments.projects(db, data))
        variants = {key: clean(json.loads(db.execute('SELECT body FROM projects WHERE id=?',
                                                    (plan[key]['id'],)).fetchone()['body']))
                    for key in ('a', 'b')}
    root = canonical(variants['a'])
    if root and urlsplit(root).path not in ('', '/'):
        raise ValueError('Для A/B-сайта используйте корень домена варианта A.')
    files = {'script': (WEB / 'site-experiment.js').read_bytes()}
    for key, project in variants.items():
        files[key] = site_files(project, store.assets, public_root=root)
    if {p for p in files['a'] if p.endswith('.html')} != {p for p in files['b'] if p.endswith('.html')}:
        raise ValueError('У вариантов A и B должны совпадать адреса страниц. Создайте копию проекта A.')
    return plan, files


def write_package(store, data, stream):
    plan, files = prepare(store, data)
    if plan['end'] < datetime.now(UTC).date().isoformat():
        raise ValueError('Период уже завершён. Выберите сегодняшнюю или будущую дату окончания.')
    manifest = dict(plan=plan, files={key: sorted(files[key]) for key in ('a', 'b')})
    with ZipFile(stream, 'w', ZIP_DEFLATED) as archive:
        archive.writestr('plan.json', json.dumps(manifest, ensure_ascii=False, indent=2))
        archive.write(Path(__file__).with_name('experiment_runtime.py'), 'experiment_runtime.py')
        archive.writestr('measure.js', files['script'])
        archive.writestr('wsgi.py', 'from experiment_runtime import load_site\n\napplication = load_site()\n')
        archive.write(WEB / 'experiment-instructions.txt', 'README.txt')
        for key in ('a', 'b'):
            for name, source in files[key].items():
                if isinstance(source, Path):
                    archive.write(source, key + '/' + name)
                else:
                    archive.writestr(key + '/' + name, source)
    with store.connect() as db:
        db.execute('INSERT INTO experiment_plans VALUES (?,?,?)',
                   (plan['trial'], plan['a']['id'], json.dumps(plan, ensure_ascii=False)))
    return plan


def import_results(db, project, result):
    if not isinstance(result, dict) or not isinstance(result.get('trial'), str):
        raise ValueError('Ожидается results.json из A/B-сайта.')
    db.execute('BEGIN IMMEDIATE')
    row = db.execute('SELECT plan FROM experiment_plans WHERE trial=? AND project=?',
                     (result['trial'], project)).fetchone()
    if not row:
        raise ValueError('Пакет не найден в истории экспорта текущего проекта A.')
    plan = json.loads(row['plan'])
    now = datetime.now(UTC)
    try:
        observed = datetime.fromisoformat(result['observed'])
        if observed.tzinfo is None or observed > now:
            raise ValueError
        observed = observed.astimezone(UTC)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError('Проверьте время сбора результатов.') from exc
    if any(not isinstance(result.get(key), dict) or not result[key].get('visitors') for key in ('a', 'b')):
        raise ValueError('Подождите, пока появятся наблюдения для обеих групп.')
    # Keep the exact export revisions even if the editor has since changed.
    report = experiments.compare(dict(plan, a=result['a'], b=result['b']), observed.date())
    for key in ('a', 'b'):
        report[key].update(plan[key])
    report.update(trial=plan['trial'], observed=observed.isoformat())
    return experiments.save_report(db, report, now)


class Preview:
    """One temporary loopback origin per editor, with no access to the editor API."""
    def __init__(self):
        self.lock = Lock()
        self.server = None

    def start(self, store, data):
        with self.lock:
            if self.server:
                raise Conflict('Сначала остановите предыдущий локальный запуск.')
            plan, files = prepare(store, data)
            plan['start'] = plan['end'] = datetime.now(UTC).date().isoformat()
            temporary = TemporaryDirectory(prefix='studio-ab-', ignore_cleanup_errors=True)
            try:
                site = Experiment(plan, files, Path(temporary.name) / 'preview.sqlite3')
                server = local_server(site)
                worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True)
                try:
                    worker.start()
                except RuntimeError:
                    server.server_close()
                    raise
            except Exception:
                temporary.cleanup()
                raise
            self.temporary = temporary
            self.server = server
            return self._status()

    def _status(self):
        if not self.server:
            return None
        site = self.server.get_app()
        return dict(url=f'http://{site.local_host}/', plan=site.plan, results=site.results())

    def status(self):
        with self.lock:
            return self._status()

    def stop(self, trial):
        with self.lock:
            if self.server and self.server.get_app().plan['trial'] != trial:
                raise Conflict('Локальный запуск изменился. Обновите результаты.')
            self._close()

    def _close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
            self.temporary.cleanup()

    def close(self):
        with self.lock:
            self._close()
