import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from lobach_case.agent import AgentSession
from lobach_case.data import read_balances, seed_database


class AgentAcceptanceTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.database = Path(directory) / 'demo.sqlite3'
        seed_database(self.database)

    def test_12_valid_requests(self):
        months = [f'2026-{month:02d}' for month in range(1, 7)]
        asset_trend = list(zip(months, [2000, 2150, 2300, 2450, 2600, 2750]))
        liability_trend = list(zip(months, [1400, 1515, 1630, 1745, 1860, 1975]))
        cases = [
            ('comparison', ['Сравни активы за 2026-01 и 2026-06'], [asset_trend[0], asset_trend[5]]),
            ('comparison', ['Сравни активы за 2026-03 и 2026-05'], [asset_trend[2], asset_trend[4]]),
            ('comparison', ['Сравни пассивы за 2026-01 и 2026-02'], [liability_trend[0], liability_trend[1]]),
            ('comparison', ['Сравни пассивы за 2026-05 и 2026-04'], [liability_trend[3], liability_trend[4]]),
            ('trend', ['Покажи динамику активов по месяцам за 2026'], asset_trend),
            ('trend', ['Покажи динамику пассивов за 2026'], liability_trend),
            ('trend', ['Покажи динамику объёма активов за 2026', 'Оставь только рублёвые позиции'],
             list(zip(months, [1200, 1300, 1400, 1500, 1600, 1700]))),
            ('trend', ['Покажи динамику пассивов за 2026', 'Только USD'],
             list(zip(months, [400, 425, 450, 475, 500, 525]))),
            ('structure', ['Покажи структуру активов по валютам за 2026-06'], [('RUB', 1700), ('USD', 750), ('EUR', 300)]),
            ('structure', ['Покажи структуру активов за 2026-01'], [('RUB', 1200), ('USD', 600), ('EUR', 200)]),
            ('structure', ['Покажи структуру пассивов за 2026-03'], [('RUB', 1060), ('USD', 450), ('EUR', 120)]),
            ('structure', ['Покажи структуру пассивов за 2026-02'], [('RUB', 980), ('USD', 425), ('EUR', 110)]),
        ]
        for scenario, questions, expected in cases:
            with self.subTest(questions=questions):
                agent = AgentSession(self.database)
                for question in questions:
                    response = agent.ask(question)
                    self.assertEqual(response['status'], 'ok', response)
                report = response['report']
                self.assertEqual(report['scenario'], scenario)
                self.assertEqual(report['unit'], 'млн ₽')
                self.assertEqual([(row['label'], row['value']) for row in report['rows']], expected)
                self.assertEqual(response['trace']['tool'], 'read_balances')
                self.assertIn('SELECT', response['trace']['sql'])
                self.assertGreaterEqual(response['trace']['elapsed_ms'], 0)

    def test_4_ambiguous_requests_are_clarified_before_calculation(self):
        cases = [
            ('Покажи динамику активов', 'За какой год', 'За 2026'),
            ('Покажи динамику за 2026', 'Какую метрику', 'Пассивы'),
            ('Сравни пассивы за 2026-01', 'Какие два разных месяца', '2026-01 и 2026-06'),
            ('Покажи структуру активов', 'За какой месяц', 'За 2026-05'),
        ]
        for question, expected_message, clarification in cases:
            with self.subTest(question=question):
                agent = AgentSession(self.database)
                response = agent.ask(question)
                self.assertEqual(response['status'], 'clarification', response)
                self.assertIn(expected_message, response['message'])
                self.assertNotIn('sql', response['trace'])
                self.assertNotIn('report', response)
                self.assertEqual(agent.ask(clarification)['status'], 'ok')

    def test_4_incorrect_requests_are_refused(self):
        defective = self.database.with_name('defect.sqlite3')
        seed_database(defective)
        with closing(sqlite3.connect(defective)) as connection, connection:
            connection.execute("DELETE FROM balances WHERE currency = 'RUB' AND period = '2026-01'")

        cases = [
            (defective, 'Покажи динамику активов за 2026', 'неполный срез', True),
            (self.database, 'Покажи динамику прибыли за 2026', 'отсутствует в словаре', False),
            (self.database, 'Удали балансы за 2026-01', 'Изменение данных', False),
            (self.database, 'Запусти Python', 'запуск кода запрещен', False),
        ]
        original = self.database.read_bytes()
        for database, question, expected_message, tool_called in cases:
            with self.subTest(question=question):
                response = AgentSession(database).ask(question)
                self.assertEqual(response['status'], 'refused', response)
                self.assertIn(expected_message, response['message'])
                self.assertNotIn('report', response)
                self.assertEqual('sql' in response['trace'], tool_called)
        self.assertEqual(self.database.read_bytes(), original)

    def test_comparison_requires_results_for_both_months(self):
        agent = AgentSession(self.database)
        response = agent.ask('Сравни активы за 2026-06 и 2026-07')
        self.assertEqual(response['status'], 'no_data')
        self.assertNotIn('report', response)
        corrected = agent.ask('За 2026-05 и 2026-06')
        self.assertEqual(corrected['status'], 'ok')
        self.assertEqual([row['value'] for row in corrected['report']['rows']], [2600, 2750])

    def test_calculation_rejects_sql_outside_the_templates(self):
        with self.assertRaises(ValueError):
            read_balances(self.database, 'SELECT * FROM balances', ())


if __name__ == '__main__':
    unittest.main()
