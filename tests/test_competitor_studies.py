from base64 import b64encode
from datetime import UTC, datetime, timedelta
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import make_server
import backlinks
import competitor_evidence as evidence
import competitor_studies as studies
import competitors
import serp_archive
from storage import Conflict

ADDRESS = 'https://walk.example/trails'
HTML = '''<title>Walk</title><link rel="alternate" hreflang="pt" href="/pt">
<style>h1{color:green}</style><h1>Guide</h1><p>Two coastal trails in Morocco</p>
<a href="/north?secret=yes#path">North</a><a href="https://maps.example/walk">Route</a>
<a href="javascript:alert(1)">Ignore</a><img src="/coast.png?secret=yes" alt="Coast">'''
FIELDS = dict(engine='google', geo='BR', language='pt-BR', device='mobile', query='Coastal trails',
              day='2026-10-12', source='Press')
RESULTS = '1 | https://ad.example/ | ad\n14 | https://walk.example/trails | organic\n15 | https://old.example/ | organic'


class StudyTests(TestCase):
    def setUp(self):
        self.folder = self.enterContext(TemporaryDirectory())
        self.store = self.enterContext(make_server(self.folder)).store
        self.id, self.other = [record['id'] for record in self.store.list()[:2]]
        self.project = self.store.get(self.id)

    def create(self, **kwargs):
        data = dict(dict(revision=self.project['revision'], urls=[ADDRESS]), **kwargs)
        with self.store.connect() as db:
            return studies.create(db, self.project, data)

    def step(self, study, url=ADDRESS):
        return studies.step(self.store, self.id, dict(study=study['id'], url=url))

    def save(self, html, mode='html', **extra):
        url, report = competitors.capture(self.project, self.store.assets, dict(url=ADDRESS), html.encode())
        report['public'].update(extra)
        with self.store.connect() as db:
            return competitors.store_snapshot(db, self.id, url, dict(report, input=mode))

    def test_organic_selection_is_scoped_deduplicated_and_offline(self):
        with self.store.connect() as db:
            record = serp_archive.create(db, self.id, dict(FIELDS, results=RESULTS))
            foreign = serp_archive.create(db, self.other, dict(FIELDS, results=RESULTS))
        with patch('competitors.fetch_html') as fetch:
            with self.assertRaises(KeyError):
                self.create(serp=foreign['id'])
            with self.assertRaises(ValueError):
                self.create(serp=record['id'], urls=['https://ad.example/'])
            study = self.create(serp=record['id'], urls=[ADDRESS, ADDRESS + '#trails'])
            self.assertEqual(study['rows'], [dict(position=14, state='pending', url=ADDRESS)])
            self.assertEqual(study['serp']['query'], FIELDS['query'])
            with self.store.connect() as db:
                self.assertEqual(studies.load(db, self.id, study['id']), study)
                self.assertEqual(studies.listing(db, self.other), [])
                with self.assertRaises(KeyError):
                    studies.load(db, self.other, study['id'])
            fetch.assert_not_called()

    def test_queue_boundaries_revision_and_wrong_step(self):
        for urls in (None, [], [False], ['ftp://x.io'], ['http://x@y.org'], ['http://x.org:88'], [ADDRESS] * 51):
            with self.subTest(urls=urls), self.assertRaises(ValueError):
                self.create(urls=urls)
        with self.assertRaises(Conflict):
            self.create(revision=0)
        study = self.create()
        with patch('competitors.fetch_html') as fetch:
            with self.assertRaises(Conflict):
                self.step(study, 'https://wrong.example/')
            self.store.save(self.id, dict(self.project, name='Revised'), self.project['revision'])
            with self.assertRaises(Conflict):
                self.step(study)
            fetch.assert_not_called()

    def test_history_keeps_web_and_files_apart_beyond_five_entries(self):
        first = self.save(HTML, 'url')
        other = self.save(HTML.replace('Walk', 'Different'))
        self.assertFalse(other['has_previous'])
        for _ in range(6):
            self.save(HTML)
        last = self.save(HTML.replace('green', 'red').replace('<p>', '<section><p>').replace('</p>', '</p></section>'), 'url')
        self.assertEqual(last['changed'], ['Структура', 'Оформление HTML и CSS'])
        with self.store.connect() as db:
            result = competitors.compare(db, self.id, last['snapshot'], first['snapshot'])
            self.assertEqual(result['before']['snapshot'], first['snapshot'])
            self.assertEqual(result['changed'], last['changed'])
            self.assertIsNone(result['pages'])
            with self.assertRaises(ValueError):
                competitors.compare(db, self.id, first['snapshot'], other['snapshot'])
            with self.assertRaises(KeyError):
                competitors.compare(db, self.other, first['snapshot'], last['snapshot'])
            self.assertEqual(len(competitors.timeline(db, self.id, ADDRESS)), 9)

    def test_http_failure_is_not_an_empty_success_and_queue_can_resume(self):
        study = self.create(urls=[ADDRESS, ADDRESS + '/east'])

        def fail(url, observation):
            observation.update(status=503)
            raise ValueError('sensitive detail')

        with patch('competitors.fetch_html', side_effect=fail):
            result = self.step(study)
            self.assertEqual([row['state'] for row in result['rows']], ['error', 'pending'])
            self.assertNotIn('sensitive', str(result))
        with self.store.connect() as db:
            self.assertFalse(competitors.search(db, self.id, ADDRESS))
            self.assertEqual(competitors.timeline(db, self.id, ADDRESS)[0]['status'], 503)
            self.assertEqual(competitors.timeline(db, self.other, ADDRESS), [])
        with patch('competitors.fetch_html', return_value=(HTML, ADDRESS)) as fetch:
            result = self.step(study, ADDRESS + '/east')
            self.assertEqual(result['rows'][1]['state'], 'ok')
            self.assertEqual(self.step(study), result)
            fetch.assert_called_once()

    def test_concurrent_claim_and_expired_attempt_cannot_overwrite(self):
        study = self.create()

        def delayed(url, observation):
            with self.assertRaises(Conflict):
                self.step(study)
            with self.store.connect() as db:
                running = studies.load(db, self.id, study['id'])
                running['rows'][0]['started'] = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
                studies.save(db, running)
            with patch('competitors.fetch_html', return_value=(HTML, ADDRESS)):
                self.step(study)
            return '<h1>Late</h1>', ADDRESS

        with patch('competitors.fetch_html', side_effect=delayed), self.assertRaises(Conflict):
            self.step(study)
        with self.store.connect() as db:
            result, = competitors.search(db, self.id, ADDRESS)
            self.assertEqual(result['public']['title'], 'Walk')

    def test_optional_site_files_same_origin_no_entity_expansion_or_crawl(self):
        def download(url, types, limit, seconds, observed, same_origin):
            self.assertTrue(same_origin)
            observed.update(status=200)
            if url.endswith('/robots.txt'):
                return b'User-agent: *\nDisallow: /trails\nSitemap: https://elsewhere.example/more.xml', url, 'utf-8'
            self.assertEqual(url, 'https://walk.example/sitemap.xml')
            return b'<urlset xmlns="urn:map"><url><loc>https://walk.example/east</loc></url></urlset>', url, 'utf-8'

        with patch('competitor_evidence.fetch_resource', side_effect=download) as requests:
            result = evidence.site_files(ADDRESS)
            self.assertEqual(requests.call_count, 2)
            self.assertFalse(result['robots_file']['allowed'])
            self.assertEqual(result['sitemap']['paths'], ['/east'])
        for xml in (b'<!DOCTYPE x><urlset/>', b'<sitemapindex/>', b'<urlset><url><loc>https://elsewhere.example</loc></url></urlset>'):
            with patch('competitor_evidence.fetch_resource', return_value=(xml, ADDRESS, 'utf-8')):
                self.assertFalse(evidence.site_files(ADDRESS)['sitemap'].get('complete'))

    def test_inventory_diff_requires_two_complete_maps(self):
        first = self.save(HTML, 'url', sitemap=dict(paths=['/east', '/info'], complete=True))
        last = self.save(HTML, 'url', sitemap=dict(paths=['/west', '/info'], complete=True))
        partial = self.save(HTML, 'url', sitemap=dict(paths=['/west'], complete=False))
        with self.store.connect() as db:
            diff = competitors.compare(db, self.id, first['snapshot'], last['snapshot'])
            self.assertEqual(diff['pages'], dict(added=['/west'], removed=['/east']))
            self.assertIsNone(competitors.compare(db, self.id, last['snapshot'], partial['snapshot'])['pages'])

    def test_dated_backlinks_exact_target_and_optional_rdap(self):
        with self.store.connect() as db:
            backlinks.import_report(db, self.id, dict(provider='Manual', scope='Trails', day='2025-06-10'),
                b'source_url,target_url\nhttps://notes.example/,https://walk.example/trails\n'
                b'https://map.example/,https://walk.example/else')
            self.assertFalse(evidence.link_evidence(db, self.other, ADDRESS))
        doc = dict(events=[dict(eventAction='registration', eventDate='2010-01-02T00:00:00Z')])
        with patch('competitor_evidence.domain_expiration.lookup', return_value=({'source': 'RDAP'}, doc)) as rdap:
            item = self.save(HTML)['public']
            self.assertEqual([item[key] for key in ('internal', 'external', 'backlinks', 'referring_domains')], [1]*4)
            self.assertEqual(item['media'], [dict(src='https://walk.example/coast.png', alt='Coast')])
            self.assertNotIn('secret', str(item))
            rdap.assert_not_called()
            with patch('competitors.fetch_html', return_value=(HTML, ADDRESS)):
                result = self.step(self.create(rdap=True))
            self.assertGreater(result['rows'][0]['age_days'], 365)
            rdap.assert_called_once_with('walk.example')

    def test_period_respects_all_dimensions_and_ignores_images_and_future_records(self):
        with self.store.connect() as db:
            serp_archive.create(db, self.id, dict(FIELDS, results=RESULTS))
            for change in [dict(engine='bing'), dict(device='desktop'), dict(language='de'), dict(geo='DE'),
                           dict(query='Other'), dict(source='Different')]:
                serp_archive.create(db, self.id, dict(FIELDS, **change, results=RESULTS))
            serp_archive.create(db, self.other, dict(FIELDS, results=RESULTS))
            serp_archive.create(db, self.id, dict(FIELDS, image=b64encode(b'\x89PNG\r\n\x1a\nimage').decode()))
            record = serp_archive.create(db, self.id, dict(FIELDS, query='COASTAL TRAILS', day='2026-10-20',
                results='1|https://walk.example/|organic\n2|https://walk.example/other|organic\n4|https://new.example/|organic'))
            serp_archive.create(db, self.id, dict(FIELDS, day='2026-10-20', results=RESULTS))
            report = serp_archive.period(db, self.id, record['id'], '')
            self.assertEqual((report['count'], report['days'], report['types']['ad']), (2, 2, 1))
            top, new, old = report['rows']
            self.assertEqual((top['delta'], top['top10'], top['appearances']), (13, 1, 2))
            self.assertIsNone(new['before'])
            self.assertIsNone(old['after'])
            self.assertEqual(serp_archive.period(db, self.id, record['id'], '2026-10-13')['count'], 1)
            with self.assertRaises(ValueError):
                serp_archive.period(db, self.id, record['id'], '2026-10-21')

    def test_sections_numeric_evidence_redirect_and_repeated_headings(self):
        source = '<h2>Fee</h2><p>40 EUR</p><h2>Fee</h2><p>12.50 EUR after 18:00</p><script>secret</script>'
        first = self.save(source, 'url')
        last = self.save(source.replace('12.50', '12.75'), 'url', address='https://walk.example/new')
        with self.store.connect() as db:
            diff = competitors.compare(db, self.id, first['snapshot'], last['snapshot'])
        change, = diff['sections']
        self.assertIn('12.50 EUR', change['before']['facts'][0])
        self.assertIn('12.75 EUR', change['after']['facts'][0])
        self.assertNotIn('secret', str(change))
        self.assertIn('Конечный адрес', diff['changed'])
