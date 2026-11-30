import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing

from openpyxl import Workbook
from lobach_case.xlsx_import import import_xlsx, inspect_xlsx
from lobach_case.data import seed_database, read_balances, QUERY_TEMPLATES


class XlsxImportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / 'sample.xlsx'
        self.destination = self.root / 'import.sqlite3'

    def write(self, rows):
        wb = Workbook()
        for row in rows:
            wb.active.append(row)
        wb.save(self.source)
        wb.close()

    def test_valid_balances(self):
        seed = self.root / 'seed.sqlite3'
        seed_database(seed)
        with closing(sqlite3.connect(seed)) as conn:
            rows = conn.execute('SELECT * FROM balances').fetchall()
        self.write([('period', 'metric', 'currency', 'amount_rub_m'), *rows])
        result = import_xlsx(self.source, self.destination, balances=True)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['row_count'], 36)
        self.assertEqual(read_balances(self.destination, QUERY_TEMPLATES['comparison'].strip(),
                                      ('assets', '2026-01', '2026-06', None, None)),
                         [{'label': '2026-01', 'value': 2000}, {'label': '2026-06', 'value': 2750}])

    def test_diagnostics_and_no_db(self):
        self.write([('name', 'amount'), ('a', 3), ('a', 3), ('b', 'oops'), ('c', None)])
        result = import_xlsx(self.source, self.destination)
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['missing_count'], 1)
        self.assertEqual(result['duplicate_count'], 1)
        self.assertEqual(result['columns'][1]['type'], 'mixed')
        self.assertFalse(self.destination.exists())

    def test_duplicate_headers(self):
        self.write([('x', 'X'), (1, 2)])
        self.assertIn('duplicate_headers', {i['code'] for i in inspect_xlsx(self.source)['issues']})

    def test_generic_import_and_no_overwrite(self):
        self.write([('name', 'amount'), ('a', 3), ('b', 4.5)])
        self.assertEqual(import_xlsx(self.source, self.destination)['status'], 'ok')
        self.assertEqual(import_xlsx(self.source, self.destination)['status'], 'error')
        with closing(sqlite3.connect(self.destination)) as conn:
            self.assertEqual(conn.execute('SELECT * FROM imported_data').fetchall(), [('a', 3.0), ('b', 4.5)])

    def test_formula_and_invalid_file(self):
        self.write([('x',), ('=1+1',)])
        self.assertIn('unsupported_cell', {i['code'] for i in inspect_xlsx(self.source)['issues']})
        self.source.write_text('not a workbook')
        self.assertEqual(inspect_xlsx(self.source)['status'], 'error')

    def test_balance_key_and_incomplete_period(self):
        self.write([('period', 'metric', 'currency', 'amount_rub_m'),
                    ('2026-01', 'assets', 'RUB', 1), ('2026-01', 'assets', 'RUB', 2)])
        result = import_xlsx(self.source, self.destination, balances=True)
        self.assertEqual(result['duplicate_key_count'], 1)
        self.assertIn('incomplete_period', {i['code'] for i in result['issues']})
        self.assertFalse(self.destination.exists())
