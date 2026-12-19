import csv
from io import StringIO
import json
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import analytics
import cannibalization
import competitors
import content_gap
from app import make_server
from presets import block


HEADER = 'provider,property,dimension,start,end,key,page,impressions,position'
BASE = 'https://press.github.io/site/'
DATE = '2026-10-01,2026-10-31'
QUERY = 'lunar mission manual'


def observation(query, suffix, impressions=10, position='4'):
    return f'google,{BASE},query_page,{DATE},{query},{BASE}{suffix},{impressions},{position}'


class SeoReviewTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.store = self.enterContext(make_server(root)).store
        self.project = self.store.get(self.store.list()[0]['id'])
        self.project.update(base=BASE, lang='en', blocks=[block('text', 'Orbital toolkit', 'Short answer.')])
        self.project['pages'] = [dict(name='Manual', slug='manual', title='Manual', lang='en', description='',
                                      blocks=[block('text', 'Orbital toolkit', 'Short answer.'),
                                              block('links', 'Related', 'Home|index.html')])]
        self.project = self.store.save(self.project['id'], self.project, self.project['revision'])

    def test_reference_summary_keeps_latest_per_source_and_project(self):
        html = b"""<html lang="en"><head><title>Review</title>
            <link rel="alternate" hreflang="en-GB" href="/en">
            <script type="application/ld+json">{}</script></head><body>
            <h1>Report</h1><nav><a href="#part">A</a><a href="/more">B</a>
            <a href="/more#other">C</a><a href="https://other.example/x">D</a></nav>
            <details><summary>Question</summary></details><img src="/_next/test.png"></body></html>"""
        address, report = competitors.capture(self.project, self.store.assets, {'url': BASE}, html)
        ident = self.project['id']
        with self.store.connect() as db, patch('competitors.datetime') as clock:
            clock.now.return_value.isoformat.return_value = '2026-12-12T12:00:00+00:00'
            for index, kind in enumerate(('url', 'html', 'html')):
                public = dict(report['public'], title=f'Review {index}')
                competitors.store_snapshot(db, ident, address, dict(report, input=kind, public=public))
            self.assertEqual(competitors.reference_summary(db, 'other'), [])
            history = competitors.search(db, ident, address)
            self.assertEqual([item['public']['title'] for item in history], ['Review 2', 'Review 1', 'Review 0'])
        with self.store.connect() as db:
            rows = competitors.reference_summary(db, ident)
        self.assertEqual([row['source'] for row in rows], ['html', 'url'])
        self.assertEqual([row['title'] for row in rows], ['Review 2', 'Review 0'])
        for row in rows:
            self.assertEqual([row[k] for k in ('paths', 'fragments', 'nav', 'details', 'h1')], [1] * 5)
            self.assertEqual(row['alternates'], 'en-gb')
            self.assertTrue(row['structured'])
            self.assertEqual(row['technology'], 'Next.js')
            self.assertNotIn('terms', row)

    def test_topic_plan_is_attributed_persistent_and_isolated(self):
        source = ('<html lang="en"><h2>Orbital toolkit</h2><p>Longer explanation.</p>'
                  '<details><summary>=What lunar telescope?</summary><p>An answer.</p></details>'
                  '<script>secret</script></html>').encode()
        with patch('competitors.fetch_html') as remote:
            address, report = competitors.capture(self.project, self.store.assets, {'url': BASE, 'page': 'manual'}, source)
            remote.assert_not_called()
        states = {row['topic']: row['state'] for row in report['coverage']['rows']}
        self.assertEqual(states, {'Orbital toolkit': 'brief', '=What lunar telescope?': 'missing'})
        self.assertEqual(report['local']['canonical'], BASE + 'manual.html')
        with self.store.connect() as db:
            saved = competitors.store_snapshot(db, self.project['id'], address, report)
        with self.store.connect() as db:
            history = competitors.search(db, self.project['id'], address)
            self.assertEqual(history[0]['snapshot'], saved['snapshot'])
            raw = competitors.export_plan(db, self.project['id'], history[0]['snapshot'])
            with self.assertRaises(KeyError):
                competitors.export_plan(db, 'other', saved['snapshot'])
        rows = list(csv.DictReader(StringIO(raw.decode('utf-8-sig'))))
        self.assertEqual(rows[0]['topic'], "'=What lunar telescope?")
        self.assertEqual((rows[0]['source'], rows[0]['input'], rows[0]['page']), (BASE, 'html', 'manual.html'))
        self.assertEqual(self.store.get(self.project['id'])['revision'], self.project['revision'])

    def test_topic_coverage_and_legacy_snapshot(self):
        outline = content_gap.outline
        ours = outline([('h2', 'Orbital toolkit'), ('p', 'A local example with five tools and three detailed diagrams.'),
                        ('p', 'We also mention deep space here.')])
        other = outline([('h2', 'Orbital toolkit'), ('h2', 'Deep space'), ('h2', 'Star charts')])
        result = content_gap.compare(other, ours, 'en', 'en-GB')
        self.assertEqual({r['topic']: r['state'] for r in result['rows']},
                         {'Orbital toolkit': 'covered', 'Deep space': 'mentioned', 'Star charts': 'missing'})
        self.assertEqual(content_gap.compare(other, ours, 'de', 'en')['status'], 'different_languages')
        with self.store.connect() as db:
            db.execute('INSERT INTO competitor_snapshots VALUES (?,?,?,?,?)',
                       ('old', self.project['id'], BASE, '2026-01-01', json.dumps({'public': {}, 'local': {}})))
            self.assertNotIn('coverage', competitors.search(db, self.project['id'], BASE)[0])
            with self.assertRaises(ValueError):
                competitors.export_plan(db, self.project['id'], 'old')

    def test_peer_urls_positions_and_local_evidence(self):
        raw = '\n'.join([HEADER, observation(QUERY, ''), observation(QUERY, 'manual.html', 23, ''),
                         observation(QUERY + ' guide', 'archive.html'),
                         observation(QUERY + ' without', 'neg.html'), observation(QUERY, 'zero.html', 0)]).encode()
        report = cannibalization.read_csv(raw)
        result = cannibalization.compare(self.project, self.store.assets, report)
        self.assertEqual(result['total'], 3)
        exact = result['pairs'][0]
        self.assertEqual(exact['match'], 'exact')
        self.assertEqual(exact['pages'][0]['local']['incoming'], ['manual.html'])
        self.assertEqual(exact['pages'][1]['local']['canonical'], BASE + 'manual.html')
        self.assertIsNone(exact['pages'][1]['position'])
        self.assertEqual(exact['pages'][0]['position'], 4)
        related = result['pairs'][1]
        self.assertEqual(related['match'], 'similar')
        self.assertTrue(any(row['local'] is None for row in related['pages']))
        self.assertEqual(self.store.get(self.project['id'])['revision'], self.project['revision'])

    def test_csv_validation_and_query_page_report_survives_other_dimensions(self):
        entry = observation(QUERY, 'manual.html')
        for invalid in [entry.replace(BASE + 'manual.html', 'https://other.example/manual'), entry + '\n' + entry,
                        entry.replace(',10,4', ',10,nan'), entry.replace(',10,4', ',-2,4'),
                        entry.replace('2026-10-31', '2025-10-31')]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                cannibalization.read_csv((HEADER + '\n' + invalid).encode())
        report = cannibalization.read_csv((HEADER + '\n' + entry).encode())
        with self.store.connect() as db:
            analytics.save_report(db, self.project['id'], report)
            db.execute('DELETE FROM analytics_query_pages')
            analytics.create_tables(db)
            self.assertEqual(cannibalization.saved(db, self.project['id']), report)
            analytics.save_report(db, self.project['id'], dict(report, dimension='page'))
        with self.store.connect() as db:
            self.assertEqual(cannibalization.saved(db, self.project['id']), report)
            self.assertIsNone(cannibalization.saved(db, 'other'))
