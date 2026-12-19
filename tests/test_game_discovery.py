from tempfile import TemporaryDirectory
import unittest
import json
from unittest.mock import patch

from app import make_server
import game_discovery
import game_monitor
import game_trend_updates
import games
import research

URL = 'https://studio.example/news/feed.xml'
RSS = b'''<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel>
  <item><title>Orbit &amp; Stars</title><link>../orbit#details</link><category>Arcade</category>
    <description><![CDATA[<p>Explore the orbit.</p>]]></description>
    <pubDate>Tue, 27 Oct 2026 10:00:00 GMT</pubDate><media:thumbnail url="/orbit.png"/></item>
  <item><title>Private target</title><link>http://127.0.0.1/app</link></item>
  <item><title>Unsafe target</title><link>javascript:alert(1)</link></item>
</channel></rss>'''
ATOM = b'''<feed xmlns="http://www.w3.org/2005/Atom" xml:base="https://studio.example/games/">
  <entry xml:base="orbit/"><title>Orbit</title><link rel="self" href="atom"/>
    <link href="release"/><link rel="enclosure" type="image/png" href="image.png"/>
    <category term="arcade" label="Arcade"/><summary type="html">&lt;p&gt;A release&lt;/p&gt;</summary>
    <published>2026-10-27T00:30:00+02:00</published></entry>
  <entry><title>Preview</title><link href="preview"/><updated>2026-10-28T10:00:00Z</updated></entry>
</feed>'''


class GameDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.server = self.enterContext(make_server(self.root))
        self.store = self.server.store

    def test_public_rss_and_atom_keep_publication_separate_from_release(self):
        self.assertEqual(game_discovery.entries(RSS, URL, 'utf-8'), [{
            'name': 'Orbit & Stars', 'source': 'https://studio.example/orbit', 'category': 'Arcade',
            'media': 'https://studio.example/orbit.png', 'description': 'Explore the orbit.', 'published': '2026-10-27',
        }])
        release, preview = game_discovery.entries(ATOM, URL, 'utf-8')
        self.assertEqual((release['source'], release['media'], release['category'], release['published']), (
            'https://studio.example/games/orbit/release', 'https://studio.example/games/orbit/image.png',
            'Arcade', '2026-10-26'))
        self.assertEqual(preview['published'], '')
        self.assertNotIn('released_on', release)

    def test_scan_deduplicates_and_keeps_review_status_after_restart(self):
        with self.store.connect() as db:
            feed = game_discovery.add_feed(db, {'url': URL, 'developer': 'Example Studio'})
        ident = feed['id']
        with patch('game_discovery.fetch_resource', return_value=(RSS, URL, 'utf-8')) as fetch:
            self.assertEqual(game_discovery.scan(self.store, ident), {'added': 1, 'observed': 1})
            self.assertEqual(game_discovery.scan(self.store, ident), {'added': 0, 'observed': 1})
        self.assertEqual(fetch.call_args.kwargs['same_origin'], True)
        with self.store.connect() as db:
            result = game_discovery.inbox(db, 'new', ident, 0)
            self.assertEqual((result['new'], result['total']), (1, 1))
            self.assertEqual(result['items'][0]['developer'], 'Example Studio')
            game_discovery.review(db, result['items'][0]['id'])
        with make_server(self.root) as server, server.store.connect() as db:
            self.assertEqual(game_discovery.inbox(db, 'new', ident, 0)['total'], 0)
            result = game_discovery.inbox(db, 'all', ident, 0)
            self.assertTrue(result['items'][0]['reviewed'])
            self.assertTrue(result['feeds'][0]['checked'])

    def test_rejects_dtd_bad_feeds_and_local_sources_without_creating_discoveries(self):
        invalid = ('https://localhost/feed', 'https://127.0.0.1/feed', 'https://[::1]/feed',
                   'https://user@example.org/feed', 'http://example.org/feed', 'https://example.org:444/feed')
        with self.store.connect() as db:
            for url in invalid:
                with self.subTest(url=url), self.assertRaises(ValueError):
                    game_discovery.add_feed(db, {'url': url, 'developer': 'Example Studio'})
            feed = game_discovery.add_feed(db, {'url': URL, 'developer': 'Example Studio'})
        payload = '<!DOCTYPE rss [<!ENTITY test "content">]><rss><channel/></rss>'.encode('utf-16')
        with patch('game_discovery.fetch_resource', side_effect=[(payload, URL, 'utf-16'), (b'<html/>', URL, 'utf-8')]):
            for message in ('DTD', 'RSS'):
                with self.assertRaisesRegex(ValueError, message):
                    game_discovery.scan(self.store, feed['id'])
        with self.store.connect() as db:
            result = game_discovery.inbox(db, 'all', '', 0)
            self.assertEqual((result['total'], result['feeds'][0]['checked']), (0, ''))

    def test_schedule_waits_for_due_time_retries_errors_and_can_be_disabled(self):
        with self.store.connect() as db:
            feed = game_discovery.add_feed(db, {'url': URL, 'developer': 'Example Studio'})
            ident = feed['id']
            self.assertEqual(game_discovery.inbox(db, 'new', '', 0)['feeds'][0]['hours'], 0)
            with patch('game_discovery.time', return_value=100):
                game_discovery.schedule(db, ident, 6)
        due = 100 + 6 * 3600
        with patch('game_discovery.fetch_resource', side_effect=[ValueError('Timed out'), (RSS, URL, 'utf-8')]) as fetch:
            self.assertFalse(game_discovery.check_due(self.store, due - 1))
            fetch.assert_not_called()
            self.assertTrue(game_discovery.check_due(self.store, due))
            self.assertFalse(game_discovery.check_due(self.store, due))
            with self.store.connect() as db:
                self.assertEqual(game_discovery.inbox(db, 'new', '', 0)['feeds'][0]['error'], 'Timed out')
            self.assertTrue(game_discovery.check_due(self.store, due + 6 * 3600))
            with self.store.connect() as db:
                result = game_discovery.inbox(db, 'new', '', 0)
                self.assertEqual((result['new'], result['feeds'][0]['error']), (1, ''))
                game_discovery.schedule(db, ident, 0)
            self.assertFalse(game_discovery.check_due(self.store, due + 86_400))
            self.assertEqual(fetch.call_count, 2)

    def test_monitor_requires_watch_and_keeps_metrics_and_geos_separate(self):
        values = [
            'country,language,engine,source,date,query,volume,interest,interest_scale,relation,seed_query',
            'GB,en,google,Public,2026-10-01,Orbit,10,4,curve-a,,',
            'GB,en,google,Public,2026-10-08,Orbit,25,18,curve-a,,',
            'CA,en,google,Public,2026-10-08,Orbit,89,83,curve-ca,,',
            'GB,en,google,Public,2026-10-08,Orbits,999,,,,',
            'GB,en,google,Public,2026-10-08,Orbit Guide,22,,,related,Orbit',
        ]
        with self.store.connect() as db:
            dataset = research.save_dataset(db, 'Public observations', research.read_csv('\n'.join(values).encode()))
            game = games.save(db, {'name': 'Orbit', 'favorite': True})
            config = dict(dataset=dataset['id'], query=' orbit ', metric='interest', period=7)
            with self.assertRaisesRegex(ValueError, 'наблюдения'):
                game_monitor.save(db, game['id'], config)
            games.save(db, dict(game, watched=True))
            game_monitor.save(db, game['id'], config)
        with make_server(self.root) as server, server.store.connect() as db:
            result = game_monitor.report(db, game['id'])
            self.assertEqual(result['settings']['query'], 'orbit')
            report = result['report']
            self.assertEqual({(row['country'], row['value']) for row in report['history']}, {('GB', 4), ('GB', 18), ('CA', 83)})
            self.assertEqual(report['series_total'], 1)
            self.assertEqual([(row['country'], row['scale'], row['before'], row['after']) for row in report['changes']],
                             [('GB', 'curve-a', 4, 18)])
            self.assertEqual(report['related'][0]['query'], 'Orbit Guide')
            self.assertEqual(games.listing(db, scope='favorite')['items'][0]['id'], game['id'])

    def test_json_feed_identity_updates_without_duplicate_or_false_release_date(self):
        entry = dict(id='orbit-1', url='/orbit', title='Orbit', content_html='<p>Useful description.</p>',
                     tags=['Arcade'], attachments=[dict(url='/cover.png', mime_type='image/png')],
                     date_modified='2026-10-10T10:00:00Z')
        def payload(*items, version='1.1'):
            return json.dumps(dict(version='https://jsonfeed.org/version/' + version, items=items)).encode()
        with self.store.connect() as db:
            feed = game_discovery.add_feed(db, dict(developer='Studio', url=URL))
        with patch('game_discovery.fetch_resource', return_value=(payload(entry), URL, 'utf-8')) as request:
            self.assertEqual(game_discovery.scan(self.store, feed['id'])['added'], 1)
            self.assertIn('application/feed+json', request.call_args.args[1])
        with self.store.connect() as db:
            saved, = game_discovery.inbox(db, 'new', feed['id'], 0)['items']
            self.assertEqual((saved['category'], saved['description'], saved['published']), ('Arcade', 'Useful description.', ''))
            self.assertTrue(saved['media'].endswith('/cover.png'))
            game_discovery.review(db, saved['id'])
        new = payload(dict(entry, url='/new', date_published='2026-10-09T05:00:00Z'), dict(entry, id='bad', url='http://localhost/'), version='1')
        self.assertEqual(game_discovery.import_feed(self.store, feed['id'], new)['added'], 0)
        with self.store.connect() as db:
            report = game_discovery.inbox(db, 'all', feed['id'], 0)
            self.assertEqual(report['new'], 0)
            self.assertEqual(report['items'][0]['published'], '2026-10-09')
            self.assertTrue(report['items'][0]['source'].endswith('/new'))
        with self.assertRaises(ValueError):
            game_discovery.entries(payload(entry, version='2'), URL, 'utf-8')

    def test_follow_new_imports_scopes_conflicts_replays_and_unwatch(self):
        header = 'country,language,engine,source,date,query,volume,interest,interest_scale,period_start'
        def rows(date, volume=10, source='Desk', country='GB', start=''):
            return research.read_csv((header + f'\n{country},en,google,{source},{date},Orbit,{volume},42,scale,{start}').encode())
        with self.store.connect() as db:
            base = research.save_dataset(db, 'Daily', rows('2026-10-01'))
            game = games.save(db, dict(name='Orbit', watched=True))
            options = dict(dataset=base['id'], query='orbit', metric='volume', period=7, follow_imports=True)
            game_monitor.save(db, game['id'], options)
            self.assertEqual(game_trend_updates.unread_count(db), 0)
            for data in (dict(base, name='Other'), dict(base, source={'provider':'google'}),
                         dict(base, rows=rows('2026-10-08', country='CA')),
                         dict(base, rows=rows('2026-10-08', source='Another')),
                         dict(base, rows=rows('2026-10-08', start='2026-10-02'))):
                game_trend_updates.observe(db, data)
            self.assertEqual(game_trend_updates.unread_count(db), 0)
            new_rows = rows('2026-10-08', 25)
            related = dict(new_rows[0], relation='related', seed_query='Orbit', query='Orbit review')
            changed = dict(base, rows=[*new_rows, related])
            game_trend_updates.observe(db, changed)
            alert, = game_trend_updates.alerts(db)['items']
            self.assertEqual((alert['before'], alert['after'], alert['dimensions']['country']), (10, 25, 'GB'))
            game_trend_updates.acknowledge(db, alert)
            game_trend_updates.observe(db, changed)
            self.assertEqual(game_trend_updates.unread_count(db), 0)
        with make_server(self.root) as server, server.store.connect() as db:
            result = game_monitor.report(db, game['id'])['report']
            self.assertEqual((result['history_total'], result['changes'][0]['delta']), (2, 15))
            self.assertEqual(result['related'][0]['query'], 'Orbit review')
            game_trend_updates.observe(db, dict(base, rows=rows('2026-10-09', 12)))
            game_trend_updates.acknowledge(db, alert)
            self.assertEqual(game_trend_updates.unread_count(db), 1)
            game_trend_updates.observe(db, dict(base, rows=rows('2026-10-09', 77)))
            self.assertEqual(game_trend_updates.unread_count(db), 0)
            self.assertEqual(game_monitor.report(db, game['id'])['report']['ambiguous'], 1)
            games.save(db, dict(game, watched=False))
            game_trend_updates.observe(db, dict(base, rows=rows('2026-10-15', 132)))
            self.assertEqual(game_trend_updates.unread_count(db), 0)
