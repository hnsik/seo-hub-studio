from tempfile import TemporaryDirectory
from unittest import TestCase

from app import make_server
import cluster_plans
import keywords
import research
from storage import Conflict

SAMPLE = b'''country,language,engine,query,source,date
BR,en,google,how to use a site,Manual CSV,2026-10-01
CA,en,google,how use a site tutorial,Manual CSV,2026-10-01
BR,en,google,buy a site,Manual CSV,2026-10-01
FR,fr,google,site officiel,Manual CSV,2026-10-01
'''


class ClusterPlanTests(TestCase):
    def test_revision_scope_split_merge_and_csv(self):
        directory = self.enterContext(TemporaryDirectory())
        with make_server(directory) as server, server.store.connect() as db:
            dataset = research.save_dataset(db, 'Example', research.read_csv(SAMPLE))
            ident = dataset['id']
            revision, original = cluster_plans.read_plan(db, ident)
            origin, commercial, french = original
            self.assertEqual(revision, 0)
            self.assertEqual(len(origin['queries']), 2)
            details = dict(revision=0, group=origin['id'], action='details', label='User guide', page='guide')
            self.assertEqual(cluster_plans.edit(db, ident, details), 1)
            with self.assertRaises(Conflict):
                cluster_plans.edit(db, ident, details)
            with self.assertRaisesRegex(ValueError, 'уже назначен'):
                cluster_plans.edit(db, ident, dict(details, revision=1, group=commercial['id']))

            move = dict(revision=1, group=origin['id'], action='move', queries=['how use a site tutorial'])
            for destination in (commercial['id'], french['id']):
                with self.assertRaisesRegex(ValueError, 'языком и намерением'):
                    cluster_plans.edit(db, ident, dict(move, destination=destination))
            self.assertEqual(cluster_plans.edit(db, ident, dict(move, destination=None, label='Tutorial')), 2)
        with make_server(directory) as server, server.store.connect() as db:
            revision, groups = cluster_plans.read_plan(db, ident)
            self.assertEqual(revision, 2)
            self.assertEqual([group['label'] for group in groups if group['page'] == 'guide'], ['User guide'])
            report = cluster_plans.listing(revision, groups, 0, 'Tutorial')
            child, = report['groups']
            self.assertEqual(child['queries'][0]['geo'], ['CA'])
            self.assertEqual(child['queries'][0]['sources'], ['Manual CSV'])
            dump = keywords.export_clusters(groups, include_pages=True)
            self.assertIn(b'source,page', dump)
            self.assertIn(b'Manual CSV,guide', dump)
            self.assertEqual(cluster_plans.edit(db, ident, dict(move, revision=2, group=child['id'],
                destination=origin['id'])), 3)
            _, merged = cluster_plans.read_plan(db, ident)
            self.assertEqual(sum(len(group['queries']) for group in merged), 4)
            self.assertEqual(len(merged), 3)
