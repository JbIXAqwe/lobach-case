import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from openpyxl import Workbook
from agent.contracts import PortError
from lobach_case.dataset_catalog import SQLiteDataGateway


class DatasetCatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.gateway = SQLiteDataGateway(self.root / 'store')
        self.deadline = monotonic() + 30
        self.kw = {'deadline': self.deadline}

    def make_xlsx(self, amount=10):
        path = self.root / 'data.xlsx'
        book = Workbook()
        sheet = book.active
        sheet.append(['period', 'metric', 'currency', 'amount_rub_m'])
        for metric in ('assets', 'liabilities'):
            for currency in ('RUB', 'USD', 'EUR'):
                sheet.append(['2026-01', metric, currency, amount])
        book.save(path)
        book.close()
        return path

    def test_import_and_card_persist(self):
        result = self.gateway.import_dataset('alice', self.make_xlsx(), **self.kw)
        self.assertEqual(result['status'], 'ok')
        self.assertNotIn('database', result)
        reopened = SQLiteDataGateway(self.root / 'store')
        card = reopened.get_card('alice', result['dataset_id'], **self.kw)
        self.assertEqual((card.row_count, card.column_count, card.first_month, card.last_month), (6, 4, '2026-01', '2026-01'))
        self.assertEqual(len(reopened.list_datasets('alice', **self.kw)), 1)
        catalog = reopened.get_catalog('alice', card.ref.id, **self.kw)
        self.assertEqual(catalog.ref, card.ref)
        self.assertEqual(catalog.metrics[0].fixed_filters[0].value, 'assets')
        self.assertEqual(catalog.metrics[0].time_semantics, 'snapshot')

    def test_different_sources_and_read_only(self):
        demo = self.gateway.create_demo('alice', **self.kw)
        imported = self.gateway.import_dataset('alice', self.make_xlsx(100), **self.kw)
        ref = self.gateway.get_card('alice', imported['dataset_id'], **self.kw).ref
        for dataset, expected in [(demo, 2000), (ref, 300), (demo, 2000)]:
            with self.gateway.open_reader('alice', dataset, **self.kw) as db:
                actual = db.execute("SELECT SUM(amount_rub_m) FROM balances WHERE metric=? AND period=?", ('assets', '2026-01')).fetchone()[0]
                self.assertEqual(actual, expected)
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute('DELETE FROM balances')
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute("ATTACH DATABASE ':memory:' AS extra")

    def test_owner_isolation(self):
        ref = self.gateway.create_demo('alice', **self.kw)
        self.assertEqual(self.gateway.list_datasets('bob', **self.kw), ())
        for fn in (self.gateway.get_card, self.gateway.get_catalog):
            with self.assertRaisesRegex(PortError, 'not_found'):
                fn('bob', ref.id, **self.kw)
        with self.assertRaisesRegex(PortError, 'not_found'):
            with self.gateway.open_reader('bob', ref, **self.kw):
                self.fail('foreign dataset opened')
        with self.assertRaisesRegex(PortError, 'not_found'):
            self.gateway.edit_dictionary('bob', ref, kind='metric', item_id='assets', label='X', description='', **self.kw)

    def test_dictionary_revision_and_stale_ref(self):
        ref = self.gateway.create_demo('alice', **self.kw)
        new = self.gateway.edit_dictionary('alice', ref, kind='metric', item_id='assets', label='Мои активы', description='Описание', **self.kw)
        self.assertNotEqual(ref.revision, new.revision)
        catalog = self.gateway.get_catalog('alice', ref.id, **self.kw)
        self.assertEqual(catalog.metrics[0].option.label, 'Мои активы')
        self.assertEqual(catalog.metrics[0].option.id, 'assets')
        self.assertEqual(catalog.metrics[0].field_id, 'amount_rub_m')
        with self.assertRaisesRegex(PortError, 'dataset_changed'):
            with self.gateway.open_reader('alice', ref, **self.kw):
                self.fail('stale revision opened')
        with self.gateway.open_reader('alice', new, **self.kw) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM balances').fetchone()[0], 36)

    def test_invalid_import_and_deadline(self):
        result = self.gateway.import_dataset('alice', self.make_xlsx(-1), **self.kw)
        self.assertEqual(result['status'], 'error')
        self.assertEqual(self.gateway.list_datasets('alice', **self.kw), ())
        self.assertEqual(list((self.root / 'store').glob('*.sqlite3')), [self.root / 'store/catalog.sqlite3'])
        with self.assertRaisesRegex(PortError, 'deadline_exceeded'):
            self.gateway.list_datasets('alice', deadline=monotonic()-1)
