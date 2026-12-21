from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app import make_server
import competitors

HTML = '<title>Example</title><link rel="canonical" href="/canonical"><h1>Guide</h1><p>Volcano volcano.</p><img src="/ x"><img alt="">'
ADDRESS = 'https://example.org/guide'

class CompetitorsTests(unittest.TestCase):
    def test_html_metrics_and_relative_canonical(self):
        result = competitors.summarize(HTML + '<script>secret secret</script>', ADDRESS)
        self.assertEqual(result['canonical'], 'https://example.org/canonical')
        self.assertEqual(result['headings'], [{'level': 'h1', 'text': 'Guide'}])
        self.assertEqual((result['words'], result['images'], result['missing_alt']), (3, 2, 1))
        self.assertNotIn('secret', result['terms'])

    def test_reports_changes_and_keeps_project_history_separate(self):
        directory = self.enterContext(TemporaryDirectory())
        with make_server(directory) as server:
            store = server.store
            project = store.get(store.list()[0]['id'])
            with patch('competitors.fetch_html', side_effect=[(HTML, ADDRESS), (HTML.replace('Guide', 'Updated'), ADDRESS)]):
                for _ in range(2):
                    address, report = competitors.capture(project, store.assets, {'url': ADDRESS})
                    with store.connect() as db:
                        saved = competitors.store_snapshot(db, project['id'], address, report)
            self.assertEqual(saved['changed'], ['Заголовки', 'Текст'])
            self.assertEqual(saved['missing_terms'], [{'term': 'volcano', 'count': 2}])
            with store.connect() as db:
                self.assertEqual(len(competitors.search(db, project['id'], ADDRESS)), 2)
                self.assertEqual(competitors.search(db, 'other-project', ADDRESS), [])
