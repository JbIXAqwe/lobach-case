import json
import sqlite3
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from agent.__main__ import CHECK_QUESTION, main
from agent.contracts import (
    AgentRequest, AnalysisPlan, ClarificationNeeded, DatasetCatalog, DatasetRef, FieldSpec, Filter,
    MetricSpec, Option, Period, PlanningInput, PortError, ReadQuery, UnsupportedRequest,
)
from agent.demo import DEMO_CATALOG, DemoConversationStore, DemoDataGateway
from agent.llm import DeepSeekAdapter, ModelError
from agent.planning_prompt import SYSTEM_PROMPT
from agent.service import BankDataAgent
from agent.sql import execute_report, prepare_report
from lobach_case.data import seed_database


def period(start, end):
    return {'start': start, 'end_exclusive': end}


def completion(decision):
    return {
        'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(decision)}}],
        'usage': {'prompt_tokens': 70, 'completion_tokens': 24},
    }


def plan(scenario, periods, *, filters=(), dimension=None, metric='assets'):
    return {
        'scenario': scenario, 'metric_id': metric, 'time_field_id': 'period',
        'periods': periods, 'dimension_id': dimension, 'filters': list(filters),
    }


class DeepSeekAgentTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.database = Path(directory) / 'demo.sqlite3'
        seed_database(self.database)
        self.adapter = DeepSeekAdapter(api_key='test-key')
        self.provider = self.enterContext(patch.object(self.adapter, '_complete'))
        self.gateway = DemoDataGateway(self.database, owner='tester')
        self.history = DemoConversationStore()
        self.agent = BankDataAgent(self.adapter, self.gateway, self.history)

    def ask(self, question='Покажи активы', *, turn='t1', user='tester'):
        return self.agent.ask(AgentRequest('chat', turn, 'demo', question), user_id=user)

    def test_comparison_uses_real_sql_and_records_fixed_filters_and_tokens(self):
        self.provider.return_value = completion({'kind': 'plan', 'plan': plan('comparison', [
            period('2026-01-01', '2026-02-01'), period('2026-06-01', '2026-07-01'),
        ])})
        result = self.ask()

        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.report.rows, ({'label': '2026-01', 'value': 2000},
                                              {'label': '2026-06', 'value': 2750}))
        self.assertEqual(result.trace.plan.filters, (Filter('metric', 'assets'),))
        self.assertEqual(result.trace.row_count, 2)
        self.assertEqual(result.trace.llm.input_tokens, 70)
        self.assertIn('assets', result.trace.query.parameters)
        self.assertNotIn('assets', result.trace.query.sql)

    def test_clarification_persists_context_and_ruble_followup_updates_sql(self):
        year = [period('2026-01-01', '2027-01-01')]
        rub = [{'field_id': 'currency', 'value': 'RUB'}]
        self.provider.side_effect = [
            completion({'kind': 'clarification', 'fields': ['period'], 'plan': plan('trend', [])}),
            completion({'kind': 'plan', 'plan': plan('trend', year)}),
            completion({'kind': 'plan', 'plan': plan('trend', year, filters=rub)}),
        ]
        clarification = self.ask('Покажи динамику активов')
        self.assertEqual(clarification.status, 'clarification')
        self.assertIsNone(clarification.trace.query)
        trend = self.ask('За 2026 год', turn='t2')
        self.assertEqual([row['value'] for row in trend.report.rows], [2000, 2150, 2300, 2450, 2600, 2750])
        filtered = self.ask('Только RUB', turn='t3')
        self.assertEqual([row['value'] for row in filtered.report.rows], [1200, 1300, 1400, 1500, 1600, 1700])
        self.assertEqual(filtered.trace.plan.filters, (Filter('metric', 'assets'), Filter('currency', 'RUB')))
        inputs = [call.args[0] for call in self.provider.call_args_list]
        self.assertEqual(inputs[1].pending_plan.metric_id, 'assets')
        self.assertEqual(inputs[2].previous_plan.periods, (Period('2026-01-01', '2027-01-01'),))

    def test_recovers_explicit_balance_parameters_when_deepseek_clarifies_again(self):
        self.provider.return_value = completion({
            'kind': 'clarification', 'fields': ['period', 'metric', 'dimension'],
            'plan': plan('trend', [], metric=None),
        })
        explicit = self.ask('Динамика активов за 2026, только RUB')
        self.assertEqual([row['value'] for row in explicit.report.rows], [1200, 1300, 1400, 1500, 1600, 1700])
        self.assertEqual(explicit.trace.llm.calls, 1)
        for index, (question, answer, missing, values) in enumerate([
            ('Динамика за 2026', 'Пассивы', 'metric', [1400, 1515, 1630, 1745, 1860, 1975]),
            ('Сравни пассивы за 2026-01', '2026-06', 'period', [1400, 1975]),
            ('Структура активов', 'За 2026-05', 'period', [1600, 720, 280]),
        ]):
            with self.subTest(question=question):
                pending = self.ask(question, turn=f'pending-{index}')
                self.assertEqual(pending.fields, (missing,))
                self.assertIsNone(pending.trace.query)
                final = self.ask(answer, turn=f'answer-{index}')
                self.assertEqual([row['value'] for row in final.report.rows], values)

    def test_preserves_explicit_currency_when_deepseek_omits_it_from_a_complete_plan(self):
        self.provider.return_value = completion({'kind': 'plan', 'plan': plan('trend', [
            period('2026-01-01', '2027-01-01'),
        ])})
        result = self.ask('Динамика активов за 2026, только RUB')
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.report.rows[0]['value'], 1200)
        self.assertEqual(result.trace.plan.filters, (Filter('metric', 'assets'), Filter('currency', 'RUB')))

    def test_structure_and_missing_period(self):
        self.provider.side_effect = [
            completion({'kind': 'plan', 'plan': plan('structure', [period('2026-06-01', '2026-07-01')],
                                                    dimension='currency')}),
            completion({'kind': 'plan', 'plan': plan('comparison', [
                period('2026-06-01', '2026-07-01'), period('2026-07-01', '2026-08-01'),
            ])}),
        ]
        structure = self.ask()
        self.assertEqual(structure.report.rows, ({'label': 'RUB', 'value': 1700},
                                                 {'label': 'USD', 'value': 750},
                                                 {'label': 'EUR', 'value': 300}))
        missing = self.ask(turn='t2')
        self.assertEqual(missing.status, 'no_data')
        self.assertIsNotNone(missing.trace.query)

    def test_refusal_and_invalid_model_output_do_not_open_the_database(self):
        payload_with_sql = plan('trend', [period('2026-01-01', '2027-01-01')])
        payload_with_sql['sql'] = 'SELECT 1'
        self.provider.side_effect = [
            completion({'kind': 'refused', 'code': 'unsupported_request'}),
            completion({'kind': 'plan', 'plan': payload_with_sql}),
            completion({'kind': 'plan', 'plan': plan('trend', [period('2026-01-01', '2027-01-01')],
                                                    filters=[{'field_id': 'amount_rub_m', 'value': 1200}])}),
        ]
        with patch.object(self.gateway, 'open_reader') as reader:
            self.assertEqual(self.ask('Удали данные').status, 'refused')
            self.assertEqual(self.ask(turn='t2').code, 'invalid_plan')
            self.assertEqual(self.ask(turn='t3').code, 'invalid_plan')
            reader.assert_not_called()

    def test_unauthorized_dataset_stops_before_calling_deepseek(self):
        self.assertEqual(self.ask(user='other').code, 'not_found')
        self.provider.assert_not_called()

    def test_clarification_draft_is_validated_before_saving_context(self):
        draft = plan('trend', [], filters=[{'field_id': 'amount_rub_m', 'value': 100}])
        self.provider.return_value = completion({'kind': 'clarification', 'fields': ['period'], 'plan': draft})
        with patch.object(self.gateway, 'open_reader') as reader:
            result = self.ask()
        self.assertEqual(result.code, 'invalid_plan')
        self.assertIsNone(result.trace.query)
        self.assertIsNone(self.history.load('tester', 'chat', deadline=monotonic() + 5).pending_plan)
        reader.assert_not_called()

    def test_new_dataset_revision_drops_previous_and_pending_plans(self):
        clarification = {'kind': 'clarification', 'fields': ['period'], 'plan': plan('trend', [])}
        self.provider.side_effect = [
            completion({'kind': 'plan', 'plan': plan('trend', [period('2026-01-01', '2027-01-01')])}),
            completion(clarification),
            completion(clarification),
        ]
        self.assertEqual(self.ask().status, 'ok')
        self.assertEqual(self.ask(turn='t2').status, 'clarification')
        revised_catalog = replace(DEMO_CATALOG, ref=DatasetRef('demo', '2'))
        with patch.object(self.gateway, 'get_catalog', return_value=revised_catalog):
            result = self.ask(turn='t3')

        self.assertEqual(result.status, 'clarification')
        self.assertEqual(result.trace.dataset, revised_catalog.ref)
        planning_input = self.provider.call_args.args[0]
        self.assertIsNone(planning_input.previous_plan)
        self.assertIsNone(planning_input.pending_plan)

    def test_model_timeout_records_usage_and_skips_sql(self):
        self.provider.side_effect = TimeoutError
        with patch.object(self.gateway, 'open_reader') as reader:
            result = self.ask()

        self.assertEqual(result.code, 'deadline_exceeded')
        self.assertEqual(result.trace.llm.calls, 1)
        self.assertIn(('plan', 'error'), [(step.stage, step.status) for step in result.trace.steps])
        self.assertIsNone(result.trace.query)
        reader.assert_not_called()

    def test_query_guard_rejects_writes_on_a_writable_synthetic_connection(self):
        prepared = prepare_report(DEMO_CATALOG, AnalysisPlan(
            scenario='trend', metric_id='assets', periods=(Period('2026-01-01', '2027-01-01'),),
        ))
        incorrect_query = replace(prepared, query=ReadQuery('UPDATE balances SET amount_rub_m = 0'))
        with closing(sqlite3.connect(self.database)) as connection:
            with self.assertRaises(PortError) as error:
                execute_report(connection, incorrect_query, deadline=monotonic() + 3)
            self.assertEqual(error.exception.code, 'query_failed')
            self.assertGreater(connection.execute('SELECT SUM(amount_rub_m) FROM balances').fetchone()[0], 0)

    def test_second_catalog_uses_its_own_columns_and_rejects_non_numeric_data(self):
        catalog = DatasetCatalog(
            DatasetRef('flows', '1'), 'Движение средств', 'cash flows',
            (
                FieldSpec(Option('date', 'Дата'), 'Posting date', 'date'),
                FieldSpec(Option('amount', 'Объём'), 'Cash amount', 'real'),
                FieldSpec(Option('unit', 'Подразделение'), 'Department', 'text', filterable=True),
            ),
            (MetricSpec(Option('volume', 'Объём'), 'sum', '₽', 'amount'),),
        )
        prepared = prepare_report(catalog, AnalysisPlan(
            scenario='trend', metric_id='volume', periods=(Period('2026-01-01', '2026-03-01'),),
            filters=(Filter('unit', "O'Reilly"),),
        ))
        with closing(sqlite3.connect(':memory:')) as connection:
            connection.execute('CREATE TABLE "cash flows" ("Posting date", "Cash amount", "Department")')
            connection.executemany('INSERT INTO "cash flows" VALUES (?, ?, ?)', [
                ('2026-01-02', 2.5, "O'Reilly"), ('2026-01-03', 10.0, 'Другой отдел'),
                ('2026-02-01', 3.0, "O'Reilly"),
            ])
            report = execute_report(connection, prepared, deadline=monotonic() + 3)
            self.assertEqual(report.rows, ({'label': '2026-01', 'value': 2.5}, {'label': '2026-02', 'value': 3.0}))
            connection.execute('INSERT INTO "cash flows" VALUES (?, ?, ?)', ('2026-02-02', 'ошибка', "O'Reilly"))
            with self.assertRaises(PortError) as error:
                execute_report(connection, prepared, deadline=monotonic() + 3)
        self.assertEqual(error.exception.code, 'invalid_data')

    def test_structure_validates_labels_against_the_catalog(self):
        catalog = DatasetCatalog(
            DatasetRef('accounts', '1'), 'Счета', 'accounts',
            (FieldSpec(Option('period', 'Месяц'), 'period', 'month'),
             FieldSpec(Option('open', 'Открыт'), 'is_open', 'boolean', groupable=True)),
            (MetricSpec(Option('count', 'Счета'), 'count_rows', 'шт.'),),
        )
        prepared = prepare_report(catalog, AnalysisPlan(
            scenario='structure', metric_id='count', dimension_id='open',
            periods=(Period('2026-01-01', '2026-02-01'),),
        ))
        with closing(sqlite3.connect(':memory:')) as connection:
            connection.execute('CREATE TABLE accounts (period TEXT, is_open INTEGER)')
            connection.executemany('INSERT INTO accounts VALUES (?, ?)', [('2026-01', 0), ('2026-01', 1)])
            report = execute_report(connection, prepared, deadline=monotonic() + 3)
            self.assertIs(report.rows[0]['label'], False)
            self.assertIs(report.rows[1]['label'], True)
            connection.execute('INSERT INTO accounts VALUES (?, ?)', ('2026-01', 'unknown'))
            with self.assertRaises(PortError) as error:
                execute_report(connection, prepared, deadline=monotonic() + 3)
            self.assertEqual(error.exception.code, 'invalid_data')


class DeepSeekCheckTests(unittest.TestCase):
    def test_check_requires_reference_totals_and_provider_usage(self):
        periods = [period('2026-01-01', '2026-02-01'), period('2026-06-01', '2026-07-01')]
        good = completion({'kind': 'plan', 'plan': plan('comparison', periods)})
        wrong = completion({'kind': 'plan', 'plan': plan('comparison', periods, metric='liabilities')})
        no_usage = {key: value for key, value in good.items() if key != 'usage'}

        for payload, expected, status in ((good, 0, 'ok'), (wrong, 1, 'error'), (no_usage, 1, 'ok')):
            with self.subTest(expected=expected, payload=payload), \
                    patch.dict('os.environ', {'DEEPSEEK_API_KEY': 'test-key'}), \
                    patch('sys.argv', ['agent', '--check']), \
                    patch.object(DeepSeekAdapter, '_complete', return_value=payload) as provider, \
                    redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()):
                self.assertEqual(main(), expected)
                provider.assert_called_once()
                self.assertEqual(provider.call_args.args[0].question, CHECK_QUESTION)
                self.assertEqual(json.loads(output.getvalue())['status'], status)


class DeepSeekAdapterTests(unittest.TestCase):
    request = PlanningInput('Покажи активы', (), (), (), ())

    def test_chat_payload_uses_json_mode_and_environment_settings(self):
        with patch.dict('os.environ', {'DEEPSEEK_API_KEY': 'env-key', 'DEEPSEEK_MODEL': 'deepseek-v4-pro',
                                       'DEEPSEEK_BASE_URL': ''}):
            adapter = DeepSeekAdapter()
        with patch('agent.llm.http.client.HTTPSConnection') as connect:
            connection = connect.return_value
            connection.sock.fileno.return_value = 1
            response = connection.getresponse.return_value.__enter__.return_value
            response.status = 200
            raw = json.dumps(completion({
                'kind': 'clarification', 'fields': ['period'], 'plan': plan('trend', []),
            })).encode()
            response.read1.side_effect = [raw, b'']
            result = adapter.plan(self.request, deadline=monotonic() + 5)

        connect.assert_called_once()
        args, kwargs = connection.request.call_args
        self.assertEqual(args, ('POST', '/chat/completions'))
        self.assertEqual(kwargs['headers']['Authorization'], 'Bearer env-key')
        body = json.loads(kwargs['body'])
        self.assertEqual(body['model'], 'deepseek-v4-pro')
        self.assertEqual(body['messages'][0], {'role': 'system', 'content': SYSTEM_PROMPT})
        self.assertEqual(body['messages'][1]['role'], 'user')
        self.assertEqual(json.loads(body['messages'][1]['content'])['question'], self.request.question)
        self.assertEqual(body['response_format'], {'type': 'json_object'})
        self.assertEqual(body['thinking'], {'type': 'disabled'})
        self.assertNotIn('env-key', kwargs['body'].decode())
        self.assertEqual(result.decision.fields, ('period',))
        self.assertEqual(result.usage.output_tokens, 24)

    def test_system_prompt_examples_match_the_planning_contract(self):
        adapter = DeepSeekAdapter(api_key='test-key')
        examples = [json.loads(line) for line in SYSTEM_PROMPT.splitlines() if line.startswith('{')]
        self.assertEqual([example['kind'] for example in examples], ['plan', 'clarification', 'refused'])
        types = (AnalysisPlan, ClarificationNeeded, UnsupportedRequest)
        with patch.object(adapter, '_complete', side_effect=[completion(example) for example in examples]):
            for expected_type in types:
                outcome = adapter.plan(self.request, deadline=monotonic() + 5)
                self.assertIsInstance(outcome.decision, expected_type)

    def test_tokenlavka_uses_its_host_path_and_model(self):
        with patch.dict('os.environ', {'DEEPSEEK_API_KEY': 'test-token', 'DEEPSEEK_MODEL': 'deepseek-v4.1-flash',
                                       'DEEPSEEK_BASE_URL': 'https://tokenlavka.com/v1/'}):
            adapter = DeepSeekAdapter()
        with patch('agent.llm.http.client.HTTPSConnection') as connect:
            connection = connect.return_value
            connection.sock.fileno.return_value = 1
            response = connection.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read1.side_effect = [json.dumps(completion({
                'kind': 'clarification', 'fields': ['period'], 'plan': plan('trend', []),
            })).encode(), b'']
            result = adapter.plan(self.request, deadline=monotonic() + 5)

        self.assertEqual(connect.call_args.args, ('tokenlavka.com',))
        args, kwargs = connection.request.call_args
        self.assertEqual(args, ('POST', '/v1/chat/completions'))
        self.assertEqual(kwargs['headers']['Authorization'], 'Bearer test-token')
        body = json.loads(kwargs['body'])
        self.assertEqual(body['model'], 'deepseek-v4.1-flash')
        self.assertEqual(body['response_format'], {'type': 'json_object'})
        self.assertNotIn('thinking', body)
        self.assertEqual(result.decision.fields, ('period',))
        self.assertEqual(result.usage.input_tokens, 70)

    def test_invalid_base_urls_are_rejected_before_using_the_key(self):
        for url in ('http://example.test/v1', 'https://user@example.test/v1',
                    'https://example.test/v1?query=1', 'https://example.test/v1#fragment'):
            with self.subTest(url=url), patch('agent.llm.http.client.HTTPSConnection') as connect:
                adapter = DeepSeekAdapter(api_key='test-token', base_url=url)
                with self.assertRaises(ModelError) as error:
                    adapter.plan(self.request, deadline=monotonic() + 5)
                self.assertEqual(error.exception.code, 'model_unavailable')
                self.assertEqual(error.exception.usage.calls, 0)
                connect.assert_not_called()

    def test_empty_key_makes_no_network_request(self):
        with patch('agent.llm.http.client.HTTPSConnection') as connect, self.assertRaises(ModelError) as error:
            DeepSeekAdapter(api_key='').plan(self.request, deadline=monotonic() + 5)
        connect.assert_not_called()
        self.assertEqual(error.exception.code, 'model_unavailable')
        self.assertEqual(error.exception.usage.calls, 0)

    def test_timeout_and_blank_response_keep_usage(self):
        adapter = DeepSeekAdapter(api_key='test-key')
        with patch.object(adapter, '_complete', side_effect=TimeoutError), self.assertRaises(ModelError) as timeout:
            adapter.plan(self.request, deadline=monotonic() + 5)
        self.assertEqual(timeout.exception.code, 'deadline_exceeded')
        self.assertEqual(timeout.exception.usage.calls, 1)

        blank = completion({})
        blank['choices'][0]['message']['content'] = ' '
        with patch.object(adapter, '_complete', return_value=blank), self.assertRaises(ModelError) as invalid:
            adapter.plan(self.request, deadline=monotonic() + 5)
        self.assertEqual(invalid.exception.code, 'invalid_plan')
        self.assertEqual(invalid.exception.usage.input_tokens, 70)


if __name__ == '__main__':
    unittest.main()
