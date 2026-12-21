import unittest
from io import BytesIO
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

from research import (FACTORS, combine_datasets, comparisons, comparison_filters, create_tables, draft_project, export_csv,
                      export_excel, read_csv, save_comparison, save_dataset, select_rows, weights_from)
from storage import Store, clean

HEADER = 'country,language,engine,query,source,date'
ROW = 'br,pt-BR,google,termo,Search Console,2026-11-25'

class ResearchTests(unittest.TestCase):
    def test_filters_and_missing_metrics(self):
        rows = read_csv((HEADER + '\n' + ROW + '\nID,id,yandex,sample,Wordstat,2026-11-24').encode())
        weights = weights_from(dict.fromkeys(FACTORS, 1))
        self.assertEqual(len(select_rows(rows, {'country': 'BR, ID'}, weights)), 2)
        selected = select_rows(rows, {'country': 'BR', 'engine': 'google', 'query': 'TERM'}, weights)
        self.assertEqual(len(selected), 1)
        self.assertIsNone(selected[0]['score'])
        self.assertEqual(selected[0]['coverage'], 0)

    def test_location_filters_match_imported_region_and_city(self):
        rows = read_csv((HEADER + ',region,city\n' +
                         ROW + ',São Paulo,Campinas\n' +
                         ROW + ',Minas Gerais,Belo Horizonte').encode())
        weights = weights_from(dict.fromkeys(FACTORS, 1))
        self.assertEqual(select_rows(rows, {'region': 'são paulo', 'city': 'campinas'}, weights)[0]['city'],
                         'Campinas')
        self.assertEqual(select_rows(rows, {'region': 'São Paulo', 'city': 'Belo Horizonte'}, weights), [])

    def test_score_and_european_csv_separator(self):
        header = HEADER + ',volume,trend,competition,content,gap,difficulty'
        row = ROW + ',99999,100,0,100,100,0'
        rows = read_csv((header.replace(',', ';') + '\n' + row.replace(',', ';')).encode())
        scored = select_rows(rows, {}, weights_from(dict.fromkeys(FACTORS, 1)))
        self.assertEqual(scored[0]['score'], 100)
        self.assertEqual(scored[0]['coverage'], 100)

    def test_export_quotes_spreadsheet_formulas(self):
        rows = read_csv((HEADER + '\n' + ROW.replace('termo', '=1+1')).encode())
        scored = select_rows(rows, {}, weights_from(dict.fromkeys(FACTORS, 1)))
        self.assertIn(b"'=1+1", export_csv(scored))

    def test_comparison_survives_a_profile_reopen_and_is_scoped_to_the_dataset(self):
        rows = read_csv((HEADER + '\n' + ROW).encode())
        weights = dict.fromkeys(FACTORS, 2)
        with TemporaryDirectory() as directory:
            store = Store(directory)
            with store.connect() as db:
                create_tables(db)
                first = save_dataset(db, 'Study', rows)['id']
                second = save_dataset(db, 'Other', rows)['id']
                item = save_comparison(db, first, {'name': ' Demand ', 'weights': weights,
                                                   'filters': {'country': 'br, ID, BR', 'after': '2026-11-25'}})
            with Store(directory).connect() as db:
                self.assertEqual(comparisons(db, first), [item])
                self.assertEqual(comparisons(db, second), [])
        self.assertEqual(item['filters'], {'country': 'BR,ID', 'after': '2026-11-25'})
        self.assertEqual(item['name'], 'Demand')
        for filters in ({'country': 'Brasil'}, {'after': '2026-11-24', 'before': '2026-11-20'}):
            with self.subTest(filters=filters), self.assertRaises(ValueError):
                comparison_filters(filters)

    def test_excel_keeps_evidence_text_and_numbers_in_their_correct_types(self):
        first = ROW.replace('termo', '=1+1')
        second = 'ID,id,yandex,other,Yandex,2026-11-26,'
        rows = read_csv((HEADER + ',volume\n' + first + ',40\n' + second).encode())
        weights = {**dict.fromkeys(FACTORS, 0), 'demand': 1}
        blob = export_excel('Study', select_rows(rows, {}, weights), {'country': 'BR,ID'}, weights)
        with ZipFile(BytesIO(blob)) as book:
            sheets = book.read('xl/workbook.xml').decode()
            for title in ('Наблюдения', 'Сравнение GEO', 'Параметры'):
                self.assertIn(title, sheets)
            self.assertIn(b'=1+1', book.read('xl/sharedStrings.xml'))
            table = ElementTree.fromstring(book.read('xl/worksheets/sheet1.xml'))
            namespace = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
            self.assertIsNone(table.find('.//x:f', namespace))
            self.assertEqual(table.find('.//x:c[@r="D2"]', namespace).get('t'), 's')
            self.assertIn(b'<v>40</v>', book.read('xl/worksheets/sheet1.xml'))

    def test_project_draft_preserves_geography_and_omits_research_source_from_page(self):
        rows = read_csv((HEADER + '\n' + ROW).encode())
        result = clean(draft_project(rows, 0))
        self.assertEqual(result['lang'], 'pt-BR')
        self.assertEqual(result['organization']['geo'], 'BR')
        self.assertEqual(result['title'], 'termo')
        self.assertNotIn(rows[0]['source'], str(result))
        with self.assertRaises(ValueError):
            draft_project(rows, 1)

    def test_combine_deduplicates_legacy_observations_and_rejects_conflicting_values(self):
        rows = read_csv((HEADER + ',site_impressions\n' + ROW + ',\n' +
                         'MX,es-MX,yandex,huerto,Yandex,2026-11-26,20').encode())
        legacy = {field: value for field, value in rows[0].items() if not field.startswith('site_')}
        legacy.pop('period_start')
        with TemporaryDirectory() as directory, Store(directory).connect() as db:
            create_tables(db)
            first = save_dataset(db, 'Legacy data', [legacy])['id']
            second = save_dataset(db, 'Mixed data', rows)['id']
            conflict = save_dataset(db, 'Conflict', [dict(rows[1], site_impressions=40)])['id']
            result = combine_datasets(db, 'Combined', [first, second])
            self.assertEqual(result['rows'], rows)
            with self.assertRaisesRegex(ValueError, 'разные показатели'):
                combine_datasets(db, 'Conflicted', [first, second, conflict])
            self.assertIsNone(db.execute("SELECT 1 FROM research WHERE name='Conflicted'").fetchone())

    def test_incorrect_data_rejected(self):
        for row in (ROW.replace('google', 'unknown'), ROW.replace('2026-11-25', '2026-02-30'), ROW + ',extra'):
            with self.subTest(row=row), self.assertRaises(ValueError):
                read_csv((HEADER + '\n' + row).encode())
        with self.assertRaises(ValueError):
            weights_from(dict.fromkeys(FACTORS, 0))
