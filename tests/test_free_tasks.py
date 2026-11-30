import tempfile
import unittest
from pathlib import Path

from lobach_case.agent import AgentSession
from lobach_case.data import seed_database
from lobach_case.datasets import DatasetCatalog, seed_secondary_database


class FreeTaskTests(unittest.TestCase):
    def test_secondary_dataset_is_independent_and_private(self):
        with tempfile.TemporaryDirectory() as directory:
            primary = Path(directory) / 'primary.sqlite3'
            secondary = Path(directory) / 'secondary.sqlite3'
            seed_database(primary)
            seed_secondary_database(secondary)
            catalog = DatasetCatalog()
            catalog.register('primary', 'alice', primary)
            catalog.register('secondary', 'bob', secondary)
            bob_dataset = catalog.get_for_chat('secondary', 'bob', 'bob')
            self.assertEqual(bob_dataset.database, secondary)
            self.assertEqual(catalog.get_for_chat('primary', 'alice', 'alice').database, primary)
            result = AgentSession(bob_dataset.database).ask('Сравни активы за 2026-01 и 2026-06')
            self.assertEqual([row['value'] for row in result['report']['rows']], [2000, 2750])
            with self.assertRaises(PermissionError):
                catalog.get_for_chat('secondary', 'alice', 'alice')
            with self.assertRaises(PermissionError):
                catalog.get_for_chat('secondary', 'bob', 'alice')


if __name__ == '__main__':
    unittest.main()
