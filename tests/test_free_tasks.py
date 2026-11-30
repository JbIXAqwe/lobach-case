import tempfile
import unittest
from pathlib import Path

from lobach_case.datasets import DatasetCatalog, seed_secondary_database
from lobach_case.export import export_report


class FreeTaskTests(unittest.TestCase):
    def test_export_writes_three_formats(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = export_report({'scenario': 'trend', 'unit': 'млн ₽', 'rows': [{'label': '2026-01', 'value': 2000}]}, Path(directory))
            self.assertEqual(set(paths), {'csv', 'xlsx', 'pdf'})
            self.assertTrue(all(path.exists() and path.stat().st_size > 0 for path in paths.values()))

    def test_secondary_dataset_is_independent_and_private(self):
        with tempfile.TemporaryDirectory() as directory:
            primary = Path(directory) / 'primary.sqlite3'
            secondary = Path(directory) / 'secondary.sqlite3'
            seed_secondary_database(secondary)
            catalog = DatasetCatalog()
            catalog.register('primary', 'alice', primary)
            catalog.register('secondary', 'bob', secondary)
            self.assertEqual(catalog.get_for_chat('secondary', 'bob', 'bob').database, secondary)
            with self.assertRaises(PermissionError):
                catalog.get_for_chat('secondary', 'alice', 'alice')


if __name__ == '__main__':
    unittest.main()
