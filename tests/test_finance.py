from tempfile import TemporaryDirectory
from unittest import TestCase
from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

import finance
from storage import Store

class FinanceTests(TestCase):
    def test_excel_export_preserves_currency_amounts_and_writes_notes_as_text(self):
        store = Store(self.enterContext(TemporaryDirectory()))
        with store.connect() as db:
            finance.create_tables(db)
            entry = dict(day='2026-11-05', currency='USD', category='ai', kind='cost', amount='5.42', note='=1+2')
            finance.record(db, 'project', entry)
            finance.record(db, 'another', dict(entry, note='exclude this project'))
            workbook = finance.export_excel(db, 'project')
        with ZipFile(BytesIO(workbook)) as archive:
            namespace = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
            cells = ElementTree.fromstring(archive.read('xl/worksheets/sheet1.xml'))
            text = archive.read('xl/sharedStrings.xml').decode()
            self.assertIsNone(cells.find('.//x:f', namespace))
            self.assertEqual(cells.find('.//x:c[@r="E2"]/x:v', namespace).text, '5.42')
            self.assertIn('=1+2', text)
            self.assertNotIn('exclude this project', text)

    def test_month_totals_separate_currencies_and_estimates(self):
        store = Store(self.enterContext(TemporaryDirectory()))
        with store.connect() as db:
            finance.create_tables(db)
            entry = dict(day='2026-11-05', currency='usd', category='content', amount='10.50', note='=SUM(1)')
            finance.record(db, 'project', dict(entry, kind='cost'))
            finance.record(db, 'project', dict(entry, kind='estimate'))
            finance.record(db, 'project', dict(entry, kind='revenue', amount='21', clicks='7'))
            finance.record(db, 'project', dict(entry, kind='cost', currency='EUR'))
            finance.record(db, 'other', dict(entry, kind='revenue'))
            finance.record(db, 'project', dict(entry, kind='cost', day='2026-10-31'))
            result = finance.report(db, 'project', '2026-11')
            usd = next(item for item in result['totals'] if item['currency'] == 'USD')
            self.assertEqual(result['total'], 4)
            self.assertEqual((usd['profit'], usd['roi'], usd['epc'], usd['estimate']), (1050, 100, 3, 1050))
            self.assertIn(b"'=SUM(1)", finance.export(db, 'project'))

    def test_rejects_non_money_amount_and_clicks_on_cost(self):
        entry = dict(day='2026-11-05', currency='USD', category='ai', kind='cost', amount='10')
        for values in (dict(entry, amount='0.001'), dict(entry, clicks='3')):
            with self.assertRaises(ValueError):
                finance.record(None, 'project', values)

    def test_invalid_csv_rolls_back_the_whole_import(self):
        store = Store(self.enterContext(TemporaryDirectory()))
        with store.connect() as db:
            finance.create_tables(db)
        header = b'day,currency,kind,category,amount\n'
        valid = b'2026-11-05,USD,cost,ai,12.50\n'
        with self.assertRaisesRegex(ValueError, 'Строка 3'):
            with store.connect() as db:
                finance.import_csv(db, 'project', header + valid + b'2026-11-05,USD,cost,ai,error\n')
        with store.connect() as db:
            self.assertEqual(finance.report(db, 'project', '2026-11')['total'], 0)
            self.assertEqual(finance.import_csv(db, 'project', header + valid), 1)
            self.assertEqual(finance.report(db, 'project', '2026-11')['total'], 1)
