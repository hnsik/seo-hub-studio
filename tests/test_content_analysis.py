from datetime import date, timedelta
from tempfile import TemporaryDirectory
from unittest import TestCase

from content_refresh import review, search_change
from duplicate_content import compare
from presets import block, project
from storage import Store


PARAGRAPH = ('An editorial guide explains how to inspect site settings carefully before publishing a revised project online.')
EXTRA = ('The workflow keeps a backup so readers can review a reliable version when the site changes later.')


class ContentAnalysisTests(TestCase):
    def test_duplicate_scope_and_language_advice(self):
        first = project('First', '', '#080810', '#9988ff', [block('text', 'Body', PARAGRAPH + '\n\n' + EXTRA)])
        second = project('Second', '', '#080810', '#9988ff', [block('text', 'Copy', PARAGRAPH.upper() + '\n\n' + EXTRA)])
        first.update(id='a' * 32, lang='en')
        second.update(id='b' * 32, lang='fr')
        first['pages'] = [{'slug': 'variant', 'name': 'Variant', 'lang': 'en',
                           'blocks': [block('text', 'Body', PARAGRAPH + '\n\n' + EXTRA.replace('readers', 'editors'))]}]
        site = compare([first])
        self.assertEqual(site['pages'], 2)
        self.assertEqual(site['match_count'], 1)
        self.assertFalse(site['matches'][0]['exact'])
        self.assertGreater(site['matches'][0]['similarity'], 65)
        self.assertIn('canonical', site['matches'][0]['recommendation'])
        report = compare([first, second])
        self.assertEqual(report['pages'], 3)
        self.assertEqual(report['matches'][0]['similarity'], 100)
        self.assertIn('перевод', report['matches'][0]['recommendation'])
        self.assertEqual({row['project'] for row in report['paragraphs'][0]}, {'First', 'Second'})

    def test_refresh_only_uses_saved_evidence_and_keeps_dates(self):
        directory = self.enterContext(TemporaryDirectory())
        store = Store(directory)
        draft = project('Draft', '', '#080810', '#9988ff', [
            block('last_updated', 'Updated', '2024-01-17'),
            block('sources', 'References', 'Manual|https://example.org/manual'),
            block('image', 'Photo', image='a' * 64 + '.png'),
        ])
        saved = store.create(draft)
        health = [{
            'requested': 'https://example.org/manual', 'http': 404, 'created': '2026-11-25T12:00:00+00:00',
        }]
        result = review(saved, store.assets, [], health, 180, today=date(2026, 11, 25))
        self.assertTrue(any('2024-01-17' in x['evidence'] for x in result['findings']))
        self.assertTrue(any('404' in x['evidence'] for x in result['findings']))
        self.assertTrue(any('Недоступный медиафайл' in x['evidence'] for x in result['findings']))
        self.assertIsNone(result['search'])
        self.assertEqual(store.get(saved['id']), saved)

    def test_refresh_date_window_compares_complete_periods_only(self):
        end = date(2026, 11, 20)
        rows = [dict(key=str(end - timedelta(days=index)), clicks=50 if index < 14 else 100, impressions=300)
                for index in range(28)]
        data = dict(provider='google', dimension='date', target='sc-domain:example.org', end=str(end), rows=rows)
        report = search_change([data])
        self.assertEqual(report['metrics'][0],
                         {'field': 'clicks', 'recent': 700, 'previous': 1400, 'change': -50.0})
        self.assertIsNone(search_change([dict(data, rows=rows[1:])]))


class RefreshEvidenceTests(TestCase):
    def setUp(self):
        from app import make_server
        self.store = self.enterContext(make_server(self.enterContext(TemporaryDirectory()))).store
        self.site = self.store.create(project('Draft', '', '#080810', '#9988ff', [
            block('sources', 'Primary', 'Manual|https://example.org/manual'),
            block('statistics', 'Usage', 'Visitors|За 2020 год\nPrice|2021 USD\nReviewed|2021-02-01'),
        ]))

    def snapshot(self, address, title, mode):
        import competitors
        payload = competitors.summarize(f'<title>{title}</title><h1>{title}</h1>', address)
        with self.store.connect() as db:
            competitors.store_snapshot(db, self.site['id'], address, dict(public=payload, input=mode))

    def test_refresh_source_compares_like_with_like_without_reading_network(self):
        import content_refresh
        from unittest.mock import patch
        from storage import Conflict
        address = 'https://example.org/manual'
        self.snapshot(address, 'One', 'url')
        self.snapshot(address, 'Two', 'html')
        self.snapshot(address + '/else', 'Other', 'url')
        with patch('competitors.fetch_html') as network:
            before = content_refresh.build(self.store, self.site)
            self.assertEqual(len(before['sources']), 1)
            self.assertFalse(any(row['changes'] for row in before['sources'][0]['observations']))
            self.snapshot(address, 'Three', 'url')
            after = content_refresh.build(self.store, self.site)
            self.assertIn('Текст', after['sources'][0]['observations'][0]['changes'])
            self.assertIn('Заголовок страницы', after['findings'][0]['evidence'])
            network.assert_not_called()
        self.assertEqual(self.store.get(self.site['id']), self.site)
        with self.assertRaises(Conflict):
            content_refresh.build(self.store, dict(self.site, revision=0))

    def test_refresh_dates_and_link_evidence_never_change_publication_date(self):
        links = dict(checked_at='2025-12-15', findings=[
            dict(kind='external', status='redirected', page='index.html', target='https://example.org/manual?a=private')])
        result = review(self.site, self.store.assets, [], [], 180, today=date(2026, 1, 1), links=links)
        content = str(result['findings'])
        for text in ['Visitors', 'Reviewed', 'прямую ссылку']:
            self.assertIn(text, content)
        for text in ['Price', 'private']:
            self.assertNotIn(text, content)
        self.assertEqual(self.store.get(self.site['id']), self.site)
