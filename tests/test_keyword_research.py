import unittest

from keyword_research import competition, export_csv, lookup
from research import SERP_FACTORS, read_csv

HEADER = 'country,language,engine,query,source,date,volume,seed_query,relation,' + ','.join(SERP_FACTORS)
SAMPLE = (
    f'{HEADER}\n'
    'BR,en,google,How to create a site?,CSV Lab,2026-10-01,80,Create a site,suggestion,10,20,30,10,20,30\n'
    'BR,en,google,HOW to create a site?,CSV Lab,2026-09-01,90,Create a site,suggestion,9,9,9,9,9,9\n'
    'DE,en,google,Best site editing tool,CSV Lab,2026-10-01,40,Create a site,related,20,20,,,,\n'
    'BR,en,google,=1+1,CSV Lab,2026-10-01,20,,direct,55,55,55,55,55,55\n'
).encode()


class KeywordResearchTests(unittest.TestCase):
    def test_latest_source_rows_and_seed_matching(self):
        rows = read_csv(SAMPLE)
        found = lookup(rows, {'keyword_type': 'question', 'seed': 'CREATE A SITE'})
        self.assertEqual(found['total'], 1)
        self.assertEqual(found['rows'][0]['volume'], 80)
        self.assertTrue(found['rows'][0]['long_tail'])
        self.assertEqual(found['rows'][0]['kind'], 'informational')
        self.assertEqual(lookup(rows, {'keyword_type': 'related'})['rows'][0]['country'], 'DE')
        self.assertIn(b"'=1+1", export_csv(lookup(rows, {})['rows']))

    def test_threshold_uses_all_factors_and_skips_ambiguous_observations(self):
        rows = read_csv(SAMPLE)
        found = competition(rows, {'max_competition': 35, 'min_volume': 70})
        self.assertEqual(found['total'], 1)
        self.assertEqual(found['incomplete'], 1)
        self.assertEqual(found['rows'][0]['organic_score'], 20)
        self.assertIn(b'organic_score,serp_quality', export_csv(found['rows'], True))
        conflict = dict(rows[0], volume=100)
        found = competition(rows + [conflict], {})
        self.assertEqual(found['total'], 0)
        self.assertEqual(found['ambiguous'], 1)
        legacy = {key: value for key, value in rows[0].items() if key not in SERP_FACTORS}
        self.assertEqual(competition([legacy], {})['incomplete'], 1)
