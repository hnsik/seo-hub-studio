from hashlib import sha256
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import make_server
from github_pages import blob_id
import github_sync as sync
from render import asset_path
from storage import Conflict
from sync_fixture import PARAMS, PREFIX, REPOSITORY, ROOT, TOKEN, PrivateGit


class SyncTests(TestCase):
    def setUp(self):
        self.folder = self.enterContext(TemporaryDirectory())
        self.server = self.enterContext(make_server(self.folder))
        self.store = self.server.store
        self.project = self.store.get(self.store.list()[0]['id'])
        self.ident = self.project['id']
        self.remote = PrivateGit()
        self.enterContext(patch('github_api.request', side_effect=self.remote))

    def compare(self, server=None, project=None, **options):
        p = project or self.store.get(self.ident)
        return (server or self.server).sync.prepare(dict(PARAMS, id=p['id'], revision=p['revision'], **options))

    def apply(self, plan, action='push', server=None, **options):
        data = dict(PARAMS, plan=plan['plan'], id=self.ident, confirmed=True,
                    reviewed=True, replace=True, action=action)
        return (server or self.server).sync.apply(dict(data, **options))

    def save(self, **fields):
        p = self.store.get(self.ident)
        return self.store.save(self.ident, dict(p, **fields), p['revision'])

    def test_push_scoped_files_and_reopen_without_credential_or_profile(self):
        self.save(organization={'group':'not shared', 'favorite':True})
        plan = self.compare()
        self.assertEqual(plan['state'],'new')
        self.assertEqual(plan['actions'],['push'])
        for flag in ['confirmed','reviewed']:
            with self.assertRaises(ValueError):
                self.apply(plan,**{flag:False})
        self.assertFalse(self.remote.updates)
        saved = self.apply(plan)
        self.assertEqual(saved['oid'], self.remote.head)
        self.assertEqual(self.remote.files['README.md'], b'untouched')
        self.assertIn(PREFIX+'site/index.html', self.remote.files)
        self.assertIn(PREFIX+'site/site.css', self.remote.files)
        self.assertNotIn('organization',json.loads(self.remote.files[PREFIX+'project.json'])['project'])
        self.assertNotIn(TOKEN,repr(self.remote.updates)+repr(plan))
        self.assertNotIn(TOKEN.encode(),self.store.database.read_bytes())
        with self.assertRaises(Conflict):
            self.apply(plan)
        with make_server(self.folder) as reopened:
            self.assertEqual(self.compare(reopened)['state'],'equal')
            self.assertEqual(sync.journal(reopened.store,self.ident)[0]['oid'],saved['oid'])

    def test_private_repository_only_with_matching_owner_and_confirmation(self):
        with self.assertRaises(ValueError):
            sync.create_repository(PARAMS)
        self.assertFalse(self.remote.calls)
        with self.assertRaises(ValueError):
            sync.create_repository(dict(PARAMS,confirmed=True,repository='other/web'))
        self.assertFalse(self.remote.created)
        self.assertEqual(sync.create_repository(dict(PARAMS,confirmed=True))['remote_id'],42)
        self.assertEqual(self.remote.created,[dict(name='web',private=True,auto_init=True)])
        for key,v in [('has_pages',True),('private',False),('visibility','public'),('archived',True)]:
            with patch.dict(self.remote.meta,{key:v}),self.assertRaises(ValueError):
                self.compare()

    def test_pull_media_on_another_machine_then_restore_previous_version(self):
        media = asset_path('avia.webp',self.store.assets).read_bytes()
        name = sha256(media).hexdigest()+'.webp'
        (self.store.assets/name).write_bytes(media)
        blocks = self.project['blocks']
        next(b for b in blocks if b['kind']=='hero')['image']=name
        self.save(blocks=blocks,title='First')
        first = self.apply(self.compare())
        self.save(title='Second')
        second = self.compare()
        self.assertEqual(second['state'],'local')
        self.assertNotIn(PREFIX+'site/assets/'+name, second['changes']['updated'])
        with self.assertRaises(Conflict):
            self.apply(second,replace=False)
        self.apply(second)
        with TemporaryDirectory() as folder,make_server(folder) as other:
            local = other.store.get(other.store.list()[0]['id'])
            plan = self.compare(other,local,commit=first['oid'])
            self.assertEqual(plan['remote']['title'],'First')
            self.assertNotIn('push',plan['actions'])
            copy=self.apply(plan,'copy',other,id=local['id'])
            self.assertEqual(other.store.get(copy['id'])['title'],'First')
            self.assertEqual((other.store.assets/name).read_bytes(),media)
            self.assertEqual(other.store.get(local['id']),local)
        self.save(organization={'folder':'Local folder'})
        restored=self.apply(self.compare(commit=first['oid']),'pull')
        self.assertEqual(self.store.get(self.ident)['title'],'First')
        self.assertEqual(self.store.get(self.ident)['organization']['folder'],'Local folder')
        self.assertEqual(self.store.history(self.ident)[0]['revision'],restored['revision']-1)
        self.assertEqual(self.compare()['state'],'remote')

    def test_two_profile_conflict_and_non_destructive_resolution(self):
        self.apply(self.compare())
        with TemporaryDirectory() as folder,make_server(folder) as other:
            local = other.store.get(other.store.list()[0]['id'])
            copy = self.apply(self.compare(other,local),'copy',other,id=local['id'])
            b = other.store.get(copy['id'])
            updated = other.store.save(b['id'],dict(b,title='Remote version'),b['revision'])
            self.save(title='Local version')
            self.apply(self.compare(other,updated),'push',other,id=b['id'])
        conflict = self.compare()
        self.assertEqual(conflict['state'],'conflict')
        for action in ('push','pull'):
            with self.assertRaises(Conflict):
                self.apply(conflict,action,replace=False)
        clone = self.apply(conflict,'copy')
        self.assertEqual(self.store.get(self.ident)['title'],'Local version')
        self.assertEqual(self.store.get(clone['id'])['title'],'Remote version')

    def test_stale_plan_moved_branch_and_atomic_push_race(self):
        stale = self.compare()
        self.save(title='next')
        with self.assertRaises(Conflict):
            self.apply(stale)
        stale = self.compare()
        self.remote.commit({'README.md':b'new'})
        with self.assertRaises(Conflict):
            self.apply(stale)
        self.remote.race=True
        plan=self.compare()
        with self.assertRaises(Conflict):
            self.apply(plan)
        self.assertFalse(self.remote.updates)
        self.assertFalse(sync.journal(self.store,self.ident))

    def test_lost_reply_inspect_before_relink(self):
        self.remote.dropped = True
        plan = self.compare()
        with self.assertRaisesRegex(Conflict,'неизвестен'):
            self.apply(plan)
        with self.assertRaises(Conflict):
            self.apply(plan)
        again=self.compare()
        self.assertEqual(again['state'],'equal')
        self.apply(again,'link')
        self.assertEqual(len(self.remote.updates),1)
        self.save(title='Next change')
        self.assertEqual(self.compare()['state'],'local')

    def test_other_files_never_deleted_and_modified_source_rejected(self):
        self.remote.commit(dict(self.remote.files, **{'studio-sync/another/secret.txt':b'other'}))
        self.apply(self.compare())
        self.assertIn('studio-sync/another/secret.txt',self.remote.files)
        site = PREFIX+'site/index.html'
        self.remote.commit(dict(self.remote.files, **{site:b'external manual edit'}))
        with self.assertRaises(Conflict):
            self.compare()
        self.assertEqual(self.remote.files[site],b'external manual edit')
        self.assertEqual(len(self.remote.updates),1)

    def test_private_content_and_invalid_destinations(self):
        for value in [TOKEN,'password=test','https://org.test/?access_token=private',
                      'me@example.org','+7 999 123 45 67','-----BEGIN PRIVATE KEY-----']:
            self.save(title=value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.compare()
        for slot in ['../folder','x/y','..','',{},'A','.git']:
            with self.assertRaises(ValueError):
                self.server.sync.prepare(dict(PARAMS,slot=slot,id=self.ident,revision=self.store.get(self.ident)['revision']))
        self.assertFalse(self.remote.updates)
        self.assertTrue(all(path.startswith(ROOT) for path in self.remote.calls))

    def test_invalid_history_bad_blob_and_plan_mismatch(self):
        plan=self.compare()
        for changes in [dict(slot='different'),dict(id='other'),dict(repository='new/name')]:
            with self.assertRaises(Conflict):
                self.apply(plan,**changes)
        self.apply(plan)
        with self.assertRaises(ValueError):
            self.compare(commit='9'*40)
        manifest = self.remote.files[PREFIX+'project.json']
        self.remote.blobs[blob_id(manifest)] = b'tampered'
        with self.assertRaises(ValueError):
            self.compare()

    def test_expired_plan_never_writes(self):
        plan=self.compare()
        with patch('github_sync.monotonic',return_value=10**15),self.assertRaises(Conflict):
            self.apply(plan)
        self.assertFalse(self.remote.updates)
