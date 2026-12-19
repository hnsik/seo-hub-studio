import unittest
from keywords import clusters, export_clusters

def row(query, country='US', language='en', source='test'):
    return dict(query=query, country=country, language=language, source=source)

class KeywordTests(unittest.TestCase):
    def test_merges_duplicate_queries_and_retains_provenance(self):
        groups = clusters([row('Example Search'), row('  example   search ', 'CA')])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]['queries'][0]['geo'], ['CA', 'US'])

    def test_clusters_variants_without_mixing_intents_or_languages(self):
        groups = clusters([row('how to play miner'), row('how play miner tutorial'),
                           row('buy miner'), row('how play miner', 'GB', 'en-GB')])
        self.assertEqual(len(groups[0]['queries']), 2)
        self.assertEqual(groups[0]['kind'], 'informational')
        self.assertEqual(len(groups), 3)
        self.assertIn(b'informational', export_clusters(groups))
