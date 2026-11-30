import io
import unittest
from openpyxl import Workbook
from lobach_case.chat_preview import PreviewChat


class PreviewChatTests(unittest.TestCase):
    def setUp(self):
        self.chat = PreviewChat()
        self.addCleanup(self.chat.close)

    def upload(self, invalid=False):
        book = Workbook()
        sheet = book.active
        sheet.append(['period', 'metric', 'currency', 'amount_rub_m'])
        for metric in ('assets', 'liabilities'):
            for currency in ('RUB', 'USD', 'EUR'):
                sheet.append(['2026-01', metric, currency, None if invalid else 10])
        buffer = io.BytesIO()
        book.save(buffer)
        book.close()
        return self.chat.upload('synthetic.xlsx', buffer.getvalue())

    def test_chat_statuses_and_trace(self):
        result = self.chat.ask('demo', 'Сравни активы')
        self.assertEqual(result['status'], 'clarification')
        result = self.chat.ask('demo', '2026-01 и 2026-06')
        self.assertEqual(result['status'], 'ok')
        self.assertEqual([r['value'] for r in result['report']['rows']], [2000, 2750])
        self.assertIn('sql', result['trace'])
        self.assertEqual(self.chat.ask('demo', 'удали данные')['status'], 'refused')
        self.assertEqual(len(self.chat.messages['demo']), 6)

    def test_import_and_separate_dialogues(self):
        uploaded = self.upload()
        self.assertEqual(uploaded['status'], 'ok')
        key = uploaded['dataset_id']
        self.chat.ask('demo', 'Сравни активы')
        self.assertEqual(self.chat.ask(key, '2026-01 и 2026-06')['status'], 'clarification')
        result = self.chat.ask(key, 'Покажи динамику активов за 2026')
        self.assertEqual(result['report']['rows'][0]['value'], 30)
        self.assertEqual(len(self.chat.messages['demo']), 2)
        self.assertEqual(self.upload(invalid=True)['status'], 'error')
        self.assertEqual(len(self.chat.datasets), 2)
        with self.assertRaises(KeyError):
            self.chat.ask('unknown', 'Сравни активы')

    def test_two_preview_sessions(self):
        other = PreviewChat()
        self.addCleanup(other.close)
        key = self.upload()['dataset_id']
        self.assertNotIn(key, other.datasets)
        with self.assertRaises(KeyError):
            other.ask(key, 'Сравни активы')
