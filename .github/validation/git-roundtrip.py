"""Cross-check Studio's GitHub API adapter against actual Git objects in a disposable repository.

Run from the verified source tree with PYTHONPATH including . and tests. No Git remote is used.
"""
from base64 import b64encode
from hashlib import sha256
from pathlib import Path
from subprocess import check_output
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs
from zipfile import ZipFile

from app import make_server
import github_sync
import profile_archive
from render import asset_path
from sync_fixture import PrivateGit, PARAMS, PREFIX, ROOT, TOKEN


class GitRepository(PrivateGit):
    def __init__(self, path):
        self.path = path
        path.mkdir()
        self.git('init', '-q', '--initial-branch=main')
        super().__init__()

    def git(self, *args, data=b''):
        return check_output(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                             '-C', str(self.path), *args], input=data)

    def commit(self, files):
        previous = getattr(self, 'head', None)
        self.git('read-tree', '--empty')
        for path, content in files.items():
            oid = self.git('hash-object', '-w', '--stdin', data=content).decode().strip()
            self.git('update-index', '--add', '--cacheinfo', '100644', oid, path)
        tree = self.git('write-tree').decode().strip()
        parents = ['-p', previous] if previous else []
        commit = self.git('commit-tree', tree, *parents, '-m', 'Studio test').decode().strip()
        self.git('update-ref', 'refs/heads/main', commit, previous or '0'*40)
        self.head = commit
        self.trees[commit] = files.copy()

    def __call__(self, route, token, data=None, **kwargs):
        assert token == TOKEN
        if route.startswith(ROOT + '/git/commits/'):
            oid = route.split('/')[-1]
            return dict(sha=oid, tree=dict(sha=self.git('rev-parse', oid+'^{tree}').decode().strip()))
        if route.startswith(ROOT + '/git/trees/'):
            oid = route.split('/')[-1].split('?')[0]
            entries = self.git('ls-tree', '-rlzt', oid).decode().split('\0')
            rows = []
            for entry in filter(None, entries):
                metadata, path = entry.split('\t')
                mode, kind, sha, size = metadata.split()
                row = dict(path=path, type=kind, mode=mode, sha=sha)
                if kind == 'blob':
                    row['size'] = int(size)
                rows.append(row)
            return dict(sha=oid, truncated=False, tree=rows)
        if route.startswith(ROOT + '/git/blobs/'):
            oid = route.split('/')[-1]
            body = self.git('cat-file', 'blob', oid)
            return dict(sha=oid, size=len(body), encoding='base64', content=b64encode(body).decode())
        if route.startswith(ROOT + '/commits?'):
            params = parse_qs(route.split('?', 1)[1])
            log = self.git('log', '-30', '--format=%H %cI', params['sha'][0], '--', params['path'][0])
            return [dict(sha=oid, commit=dict(committer=dict(date=stamp)))
                    for oid, stamp in (row.split() for row in log.decode().splitlines())]
        return super().__call__(route, token, data, **kwargs)


def compare(server, ident, commit=''):
    revision = server.store.get(ident)['revision']
    return server.sync.prepare(dict(PARAMS, id=ident, revision=revision, commit=commit))


def apply(server, ident, plan, action):
    return server.sync.apply(dict(PARAMS, id=ident, plan=plan['plan'], action=action,
                                  replace=True, reviewed=True, confirmed=True))


def save(server, ident, **fields):
    source = server.store.get(ident)
    server.store.save(ident, dict(source, **fields), source['revision'])


def run(root):
    repo = GitRepository(root / 'git')
    archive = root / 'profile.zip'
    with patch('github_api.request', side_effect=repo), make_server(root/'one') as a, make_server(root/'two') as b:
        ident = a.store.list()[0]['id']
        media = asset_path('avia.webp', a.store.assets).read_bytes()
        filename = sha256(media).hexdigest()+'.webp'
        (a.store.assets / filename).write_bytes(media)
        blocks = a.store.get(ident)['blocks']
        next(block for block in blocks if block['kind'] == 'hero')['image'] = filename
        save(a, ident, blocks=blocks, title='Начальная версия', organization={'folder':'Private workspace'})
        original = apply(a, ident, compare(a, ident), 'push')['oid']
        assert original == repo.head
        assert compare(a, ident)['state'] == 'equal'
        first = b.store.list()[0]['id']
        other = apply(b, first, compare(b, first), 'copy')['id']
        assert (b.store.assets / filename).read_bytes() == media
        for n in range(3):
            save(b, other, title=f'Вторая копия {n}')
            apply(b, other, compare(b, other), 'push')
        save(a, ident, title='Локальное изменение')
        plan = compare(a, ident)
        assert plan['state'] == 'conflict' and len(plan['history']) == 4
        copy = apply(a, ident, plan, 'copy')['id']
        assert a.store.get(copy)['title'] == 'Вторая копия 2'
        assert a.store.get(ident)['title'] == 'Локальное изменение'
        apply(a, ident, compare(a, ident, original), 'pull')
        assert a.store.get(ident)['title'] == 'Начальная версия'
        assert a.store.get(ident)['organization']['folder'] == 'Private workspace'
        assert compare(a, ident)['state'] == 'remote'
        assert repo.git('show', 'HEAD:README.md') == b'untouched'
        assert repo.git('show', 'HEAD:'+PREFIX+'site/assets/'+filename) == media
        assert b'Private workspace' not in repo.git('show', 'HEAD:'+PREFIX+'project.json')
        assert not repo.git('remote').strip()
        repo.git('fsck', '--full', '--strict')
        assert repo.git('rev-list', '--count', 'HEAD').strip() == b'5'
        print('Git object integrity passed. Two profiles, four Studio commits, a conflict, a copy and a restore.')
        access = a.gateway.start(dict(channels=['mobile','mcp'], confirmed=True, projects=[ident], two_factor=True))
        profile_archive.write_archive(a.store.root, archive)
        a.gateway.close()
        with ZipFile(archive) as z:
            assert z.testzip() is None
            for name in z.namelist():
                payload = z.read(name)
                for secret in [TOKEN, access['key'], access['pair'], access['seed']]:
                    assert secret and secret.encode() not in payload
        restored = profile_archive.restore_archive(a.store.root, archive)
        with make_server(restored) as c:
            assert not c.gateway.status()['active']
            assert github_sync.journal(c.store, ident) == github_sync.journal(a.store, ident)
            assert compare(c, ident)['state'] == 'remote'
            assert c.store.get(ident) == a.store.get(ident)
            assert c.store.history(ident) == a.store.history(ident)
            assert (c.store.assets / filename).read_bytes() == media
            print('ZIP restored media, sync checkpoint and revision history. No active access or credentials.')


with TemporaryDirectory() as directory:
    run(Path(directory))
