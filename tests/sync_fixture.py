"""Small in-memory GitHub REST and GraphQL fixture with immutable commit trees."""
from base64 import b64decode, b64encode
from urllib.parse import parse_qs
from github_pages import blob_id

REPOSITORY = 'studio-fixture/web'
TOKEN = 'github_pat_test_fixture'
ROOT = '/repos/' + REPOSITORY
PARAMS = dict(repository=REPOSITORY, token=TOKEN, slot='museum')
PREFIX = 'studio-sync/museum/'


class PrivateGit:
    def __init__(self):
        self.meta = dict(full_name=REPOSITORY, id=42, private=True, visibility='private',
                         has_pages=False, default_branch='main')
        self.blobs = {}
        self.trees = {}
        self.created = []
        self.updates = []
        self.calls = []
        self.dropped = False
        self.race = False
        self.commit({'README.md': b'untouched'})

    def commit(self, files):
        self.head = blob_id(str(len(self.trees)).encode())
        self.trees[self.head] = files.copy()
        self.blobs.update({blob_id(content):content for content in files.values()})

    @property
    def files(self):
        return self.trees[self.head]

    def __call__(self, route, token, data=None, **kwargs):
        assert token == TOKEN
        self.calls.append(route)
        if route == '/user':
            return dict(login='studio-fixture')
        if route == '/user/repos':
            self.created.append(data)
            return self.meta
        if route == ROOT:
            return self.meta
        if route == ROOT + '/git/ref/heads/main':
            return dict(ref='refs/heads/main',object=dict(type='commit',sha=self.head))
        if route.startswith(ROOT + '/commits?'):
            query = parse_qs(route.split('?')[1])
            assert query['sha'] == [self.head]
            path = query['path'][0]
            return [dict(sha=oid,commit=dict(committer=dict(date='2026-11-01T12:00:00Z')))
                    for oid,files in reversed(self.trees.items()) if path in files][:30]
        if route.startswith(ROOT + '/git/commits/'):
            oid = route.split('/')[-1]
            assert oid in self.trees
            return dict(sha=oid,tree=dict(sha=oid))
        if route.startswith(ROOT + '/git/trees/'):
            oid = route.split('/')[-1].split('?')[0]
            rows = [dict(path=k, type='blob',mode='100644',size=len(b),sha=blob_id(b))
                    for k,b in self.trees[oid].items()]
            return dict(sha=oid,truncated=False,tree=rows)
        if route.startswith(ROOT + '/git/blobs/'):
            oid = route.split('/')[-1]
            content = self.blobs[oid]
            return dict(encoding='base64',content=b64encode(content).decode(),size=len(content),sha=oid)
        assert route == '/graphql',route
        args = data['variables']['input']
        assert args['branch'] == dict(branchName='main', repositoryNameWithOwner=REPOSITORY)
        if self.race or self.head != args['expectedHeadOid']:
            return dict(errors=[dict(type='STALE_DATA')])
        files = self.files.copy()
        for entry in args['fileChanges']['additions']:
            files[entry['path']] = b64decode(entry['contents'],validate=True)
        for entry in args['fileChanges']['deletions']:
            del files[entry['path']]
        self.updates.append(args)
        self.commit(files)
        if self.dropped:
            raise ValueError('Disconnected')
        return dict(data=dict(createCommitOnBranch=dict(commit=dict(oid=self.head))))
