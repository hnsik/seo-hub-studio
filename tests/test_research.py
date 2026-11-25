import unittest

from research import FACTORS, export_csv, read_csv, select_rows, weights_from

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

    def test_incorrect_data_rejected(self):
        for row in (ROW.replace('google', 'unknown'), ROW.replace('2026-11-25', '2026-02-30'), ROW + ',extra'):
            with self.subTest(row=row), self.assertRaises(ValueError):
                read_csv((HEADER + '\n' + row).encode())
        with self.assertRaises(ValueError):
            weights_from(dict.fromkeys(FACTORS, 0))
