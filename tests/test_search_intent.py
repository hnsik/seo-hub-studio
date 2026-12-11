from datetime import date
from io import BytesIO
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from app import make_server
from keyword_research import export_excel, lookup
from research import read_csv
from research_xlsx import read_excel
import search_intent
from storage import Conflict
from test_keyword_research import SAMPLE


class SearchIntentTests(unittest.TestCase):
    def test_classification_preserves_signals_and_scopes_commercial_use(self):
        data = dict(country='UA', topic='allowed', queries=['how to choose', 'studio sign in', 'compare models',
                    'buy parts', 'compare price', 'лунный камень', '  BUY parts  ', 'how to choose?'])
        rows = search_intent.analyze(data)['rows']
        self.assertEqual([row['kind'] for row in rows],
                         ['informational', 'navigational', 'comparative', 'commercial', 'mixed', 'unknown', 'informational'])
        self.assertEqual(rows[1]['signals'], {'navigational': ['sign in']})
        for topic in ('unknown', 'restricted'):
            held = search_intent.analyze(dict(data, topic=topic))['rows']
            self.assertTrue(held[3]['commercial_held'])
            self.assertEqual(held[3]['kind'], 'unknown')
            self.assertEqual(held[4]['kind'], 'comparative')
            self.assertIn('commercial', held[4]['signals'])

    def test_review_reopens_and_an_old_tab_cannot_replace_it(self):
        with TemporaryDirectory() as root:
            with make_server(root) as server, server.store.connect() as db:
                ident = server.store.list()[0]['id']
                body = dict(revision=0, country='UA', topic='unknown', queries=['личный кабинет'])
                report = search_intent.save(db, ident, body)
            with make_server(root) as server, server.store.connect() as db:
                self.assertEqual(search_intent.saved(db, ident), report)
                with self.assertRaises(Conflict):
                    search_intent.save(db, ident, body)
                with self.assertRaises(ValueError):
                    search_intent.save(db, ident, dict(body, revision=1, country='ZZ'))
                self.assertEqual(search_intent.save(db, ident, dict(body, revision=1, queries=['сколько?']))['revision'], 2)

    def test_excel_keeps_numeric_volume_and_literal_query_cells(self):
        rows = lookup(read_csv(SAMPLE), {})['rows']
        with ZipFile(BytesIO(export_excel(rows))) as archive:
            sheet = archive.read('xl/worksheets/sheet1.xml')
            self.assertNotIn(b'<f>', sheet)
            self.assertIn(b'<v>80</v>', sheet)
            self.assertIn(b'=1+1', archive.read('xl/sharedStrings.xml'))

    def test_xlsx_roundtrip_uses_shared_validation_and_literal_values(self):
        from openpyxl import Workbook
        from research import REQUIRED

        rows = lookup(read_csv(SAMPLE), {})['rows']
        imported = read_excel(export_excel(rows))
        self.assertEqual({r['query'] for r in imported}, {r['query'] for r in rows})
        book = Workbook()
        sheet = book.active
        sheet.title = 'Наблюдения'
        sheet.append(REQUIRED)
        sheet.append(['GB', 'en', 'google', 'garden', 'Desk', date(2026, 11, 1)])

        def contents():
            stream = BytesIO()
            book.save(stream)
            return stream.getvalue()

        self.assertEqual(read_excel(contents())[0]['date'], '2026-11-01')
        sheet['D2'] = '=1+1'
        with self.assertRaisesRegex(ValueError, 'формулы'):
            read_excel(contents())
        with self.assertRaises(ValueError):
            read_excel(b'unsupported workbook')
        book.close()
