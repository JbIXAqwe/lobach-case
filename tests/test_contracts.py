import json
import unittest
from dataclasses import asdict

from agent.contracts import (
    AgentTrace,
    AnalysisPlan,
    AppliedPlan,
    ClarificationResponse,
    DatasetRef,
    FailureResponse,
    Filter,
    MetricSpec,
    ModelUsage,
    Option,
    Period,
    ReadQuery,
    Report,
    ReportColumn,
    ReportResponse,
)


class AgentValueContractTests(unittest.TestCase):
    def test_period_requires_canonical_dates_and_a_positive_duration(self):
        cases = (
            ('20260101', '2026-02-01'),
            ('2026-02-29', '2026-03-01'),
            ('2026-02-01', '2026-02-01'),
            ('2026-02-01', '2026-01-01'),
        )
        for start, end in cases:
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                Period(start, end)

    def test_report_rejects_ambiguous_columns_and_mismatched_rows(self):
        label = ReportColumn('label', 'Месяц', 'month')
        value = ReportColumn('value', 'Активы', 'integer')
        cases = (
            ((label, label), ({'label': '2026-01'},)),
            ((label, value), ({'label': '2026-01'},)),
            ((label, value), ({'label': '2026-01', 'value': 1200, 'other': 1},)),
        )
        for columns, rows in cases:
            with self.subTest(columns=columns, rows=rows), self.assertRaises(ValueError):
                Report(scenario='trend', metric='Активы', unit='млн ₽', columns=columns, rows=rows)

    def test_applied_plan_keeps_metric_filters_alongside_user_filters(self):
        fixed = Filter('metric', 'assets')
        currency = Filter('currency', 'RUB')
        overlapping_filter = Filter('metric', 'liabilities')
        metric = MetricSpec(Option('assets', 'Активы'), 'sum', 'млн ₽', 'amount_rub_m', (fixed,))
        draft = AnalysisPlan(
            scenario='trend', metric_id='assets', time_field_id='period',
            periods=(Period('2026-01-01', '2026-02-01'),),
            filters=(currency, fixed, overlapping_filter),
        )

        applied = AppliedPlan.from_analysis(draft, metric)

        self.assertEqual(applied.periods, draft.periods)
        self.assertEqual(applied.filters, (fixed, currency, overlapping_filter))

    def test_sql_trace_requires_the_applied_plan(self):
        with self.assertRaises(ValueError):
            AgentTrace(turn_id='turn-1', elapsed_ms=1, plan=AnalysisPlan(), query=ReadQuery('SELECT 1'))


class AgentResponseContractTests(unittest.TestCase):
    def test_report_preserves_the_chat_fields_and_serializes_the_trace(self):
        period = Period('2026-01-01', '2026-02-01')
        draft = AnalysisPlan(
            scenario='trend', metric_id='assets', time_field_id='period',
            periods=(period,), filters=(Filter('currency', 'RUB'),),
        )
        metric = MetricSpec(
            option=Option('assets', 'Активы'), aggregation='sum', unit='млн ₽',
            field_id='amount_rub_m', fixed_filters=(Filter('metric', 'assets'),),
        )
        plan = AppliedPlan.from_analysis(draft, metric)
        query = ReadQuery(
            'SELECT period AS label, SUM(amount_rub_m) AS value FROM balances '
            'WHERE metric = ? AND period = ? AND currency = ? GROUP BY period',
            ('assets', '2026-01', 'RUB'),
        )
        response = ReportResponse(
            report=Report(
                scenario='trend', metric='Активы', unit='млн ₽',
                columns=(ReportColumn('label', 'Месяц', 'month'), ReportColumn('value', 'Активы', 'integer')),
                rows=({'label': '2026-01', 'value': 1200},),
            ),
            trace=AgentTrace(
                turn_id='turn-1', elapsed_ms=30, dataset=DatasetRef('balances', '1'),
                plan=plan, query=query, row_count=1,
                llm=ModelUsage(calls=1, elapsed_ms=22, input_tokens=150, output_tokens=40),
            ),
        )

        payload = json.loads(json.dumps(asdict(response), ensure_ascii=False, allow_nan=False))
        self.assertEqual(payload['status'], 'ok')
        self.assertEqual(payload['report']['metric'], 'Активы')
        self.assertEqual(payload['report']['unit'], 'млн ₽')
        self.assertEqual(payload['report']['rows'], [{'label': '2026-01', 'value': 1200}])
        self.assertEqual(payload['trace']['plan']['periods'][0]['end_exclusive'], '2026-02-01')
        self.assertEqual(payload['trace']['plan']['filters'], [
            {'field_id': 'metric', 'value': 'assets'},
            {'field_id': 'currency', 'value': 'RUB'},
        ])
        self.assertEqual(payload['trace']['query']['parameters'], ['assets', '2026-01', 'RUB'])
        self.assertEqual(payload['trace']['llm']['input_tokens'], 150)

    def test_clarification_has_a_message_and_trace_for_the_chat(self):
        response = ClarificationResponse(
            message='За какой год показать динамику?', fields=('period',),
            trace=AgentTrace(turn_id='turn-2', elapsed_ms=12),
        )

        payload = asdict(response)
        self.assertEqual(payload['status'], 'clarification')
        self.assertEqual(payload['fields'], ('period',))
        self.assertTrue(payload['message'])
        self.assertIsNone(payload['trace']['query'])
        self.assertNotIn('report', payload)

    def test_refusal_has_a_stable_code_and_no_report(self):
        response = FailureResponse(
            status='refused', code='unsupported_request', message='Доступны только запросы на чтение.',
            trace=AgentTrace(turn_id='turn-3', elapsed_ms=3),
        )

        payload = asdict(response)
        self.assertEqual(payload['status'], 'refused')
        self.assertEqual(payload['code'], 'unsupported_request')
        self.assertIsNone(payload['trace']['query'])
        self.assertNotIn('report', payload)


if __name__ == '__main__':
    unittest.main()
