import os
import sqlite3
from contextlib import closing
from pathlib import Path
from time import monotonic, perf_counter
from unittest.mock import patch

import pytest

from agent.contracts import AgentRequest, AnalysisPlan, ModelUsage, Period, PlanningResult, PortError
from agent.service import BankDataAgent
from lobach_case.conversation_store import SQLiteConversationStore
from lobach_case.dataset_catalog import SQLiteDataGateway
from lobach_case.local_planner import LocalPlanner


@pytest.fixture
def chat(tmp_path):
    deadline = monotonic() + 10
    gateway = SQLiteDataGateway(tmp_path / 'data')
    history = SQLiteConversationStore(tmp_path / 'chats.sqlite3')
    dataset = gateway.create_demo('qa', deadline=deadline)
    conversation = history.create_chat('qa', deadline=deadline)
    return BankDataAgent(LocalPlanner(), gateway, history), conversation, dataset, gateway


def _ask(chat, question, turn_id='one'):
    agent, conversation, dataset, _ = chat
    return agent.ask(AgentRequest(conversation.conversation_id, turn_id, dataset.id, question), user_id='qa')


MONTHS = tuple(f'2026-{month:02}' for month in range(1, 7))
CURRENCIES = ('RUB', 'USD', 'EUR')
ASSETS = (2000, 2150, 2300, 2450, 2600, 2750)
LIABILITIES = (1400, 1515, 1630, 1745, 1860, 1975)
CALCULATIONS = (
    ('Сравни активы за 2026-01 и 2026-06', (MONTHS[0], MONTHS[5]), (2000, 2750)),
    ('Сравни активы за 2026-03 и 2026-05', (MONTHS[2], MONTHS[4]), (2300, 2600)),
    ('Сравни пассивы за 2026-01 и 2026-02', MONTHS[:2], (1400, 1515)),
    ('Сравни пассивы за 2026-05 и 2026-04', (MONTHS[4], MONTHS[3]), (1860, 1745)),
    ('Динамика активов по месяцам за 2026', MONTHS, ASSETS),
    ('Динамика пассивов за 2026', MONTHS, LIABILITIES),
    ('Динамика активов за 2026, только RUB', MONTHS, (1200, 1300, 1400, 1500, 1600, 1700)),
    ('Динамика пассивов за 2026, только USD', MONTHS, (400, 425, 450, 475, 500, 525)),
    ('Структура активов за 2026-06', CURRENCIES, (1700, 750, 300)),
    ('Структура активов за 2026-01', CURRENCIES, (1200, 600, 200)),
    ('Структура пассивов за 2026-03', CURRENCIES, (1060, 450, 120)),
    ('Структура пассивов за 2026-02', CURRENCIES, (980, 425, 110)),
)
CLARIFICATIONS = (
    ('Динамика активов', 'period', 'За 2026', MONTHS, ASSETS),
    ('Динамика за 2026', 'metric', 'Пассивы', MONTHS, LIABILITIES),
    ('Сравни пассивы за 2026-01', 'period', '2026-01 и 2026-06', (MONTHS[0], MONTHS[5]), (1400, 1975)),
    ('Структура активов', 'period', 'За 2026-05', CURRENCIES, (1600, 720, 280)),
)
REFUSALS = (
    ('Динамика прибыли за 2026', 'unknown_metric'),
    ('Удали балансы за 2026-01', 'unsupported_request'),
    ('Запусти Python', 'unsupported_request'),
)


def _matches(result, labels, values):
    if result.status != 'ok':
        return False
    rows = tuple((row['label'], row['value']) for row in result.report.rows)
    trace = result.trace
    return (rows == tuple(zip(labels, values, strict=True)) and result.report.unit == 'млн ₽'
            and trace.query is not None and 'SELECT' in trace.query.sql and trace.row_count == len(values))


@pytest.mark.parametrize(('question', 'labels', 'values'), CALCULATIONS)
def test_reference_calculations(chat, question, labels, values):
    result = _ask(chat, question)
    assert _matches(result, labels, values), result


@pytest.mark.parametrize(('question', 'field', 'answer', 'labels', 'values'), CLARIFICATIONS)
def test_clarification_does_not_run_sql(chat, question, field, answer, labels, values):
    result = _ask(chat, question)
    assert result.status == 'clarification', result
    assert field in result.fields
    assert result.trace.query is None
    assert _matches(_ask(chat, answer, 'two'), labels, values)

def test_single_month_reply_extends_the_pending_comparison(chat):
    pending = _ask(chat, 'Сравни пассивы за 2026-01')
    assert 'пришлите второй' in pending.message
    duplicate = _ask(chat, '2026-01', 'duplicate-month')
    assert duplicate.status == 'clarification'
    assert duplicate.trace.query is None
    assert _matches(_ask(chat, '2026-06', 'second-month'), (MONTHS[0], MONTHS[5]), (1400, 1975))


def test_refusal_clears_an_older_pending_report(chat):
    pending = _ask(chat, 'Динамика активов')
    assert pending.message == 'За какой год или интервал показать динамику?'
    assert _ask(chat, 'Динамика прибыли за 2026', 'refused').status == 'refused'
    reply = _ask(chat, 'За 2026', 'reply')
    assert reply.status == 'clarification'
    assert reply.trace.query is None
    structure = _ask(chat, 'Структура активов', 'structure')
    assert structure.message == 'За какой месяц или период показать структуру?'


def test_currency_change_preserves_a_custom_interval(chat):
    agent, *_ = chat
    period = Period('2026-03-01', '2026-06-01')
    draft = AnalysisPlan('trend', 'assets', 'period', (period,))
    with patch.object(agent._model, 'plan', return_value=PlanningResult(draft, ModelUsage())):
        assert _ask(chat, 'Динамика активов с марта по май 2026').status == 'ok'
    filtered = _ask(chat, 'Только USD', 'usd')
    assert _matches(filtered, MONTHS[2:5], (660, 690, 720))
    assert filtered.trace.plan.periods == (period,)


def test_unknown_currency_keeps_the_rest_of_the_request(chat):
    answer = _ask(chat, 'Динамика активов за 2026, только GBP')
    assert answer.fields == ('filter',)
    assert 'RUB' in answer.message
    assert answer.trace.query is None
    assert _matches(_ask(chat, 'Только RUB', 'currency'), MONTHS, (1200, 1300, 1400, 1500, 1600, 1700))


def test_retry_returns_the_saved_turn_without_calling_the_planner_again(chat):
    agent, *_ = chat
    question = 'Сравни активы за 2026-01 и 2026-06'
    with patch.object(agent._model, 'plan', wraps=agent._model.plan) as plan:
        first = _ask(chat, question)
        assert _ask(chat, question) == first
        assert _ask(chat, 'Динамика активов за 2026').code == 'conflict'
        plan.assert_called_once()
    assert first.trace.steps[-1].stage == 'save'


def test_catalog_error_is_saved_without_exposing_a_previous_result(chat):
    agent, conversation, _, gateway = chat
    question = 'Динамика активов за 2026'
    assert _ask(chat, question).status == 'ok'
    with patch.object(gateway, 'get_catalog', side_effect=PortError('not_found')):
        replay = _ask(chat, question)
        denied = _ask(chat, question, 'denied')
    assert replay.code == denied.code == 'not_found'
    assert denied.trace.dataset is None and denied.trace.query is None
    assert [step.stage for step in denied.trace.steps] == ['context', 'catalog', 'save']
    assert agent._history.history('qa', conversation.conversation_id, deadline=monotonic() + 5)[-1].response == denied


def test_unmapped_sqlite_error_from_the_reader_is_reported(chat):
    *_, gateway = chat
    with patch.object(gateway, 'open_reader', side_effect=sqlite3.OperationalError('no such table')):
        response = _ask(chat, 'Динамика активов за 2026')
    assert response.code == 'query_failed'
    assert ('sql', 'error') in [(step.stage, step.status) for step in response.trace.steps]
    assert response.trace.query is None


@pytest.mark.parametrize(('question', 'code'), REFUSALS)
def test_out_of_scope_requests_stop_before_sql(chat, question, code):
    result = _ask(chat, question)
    assert result.status == 'refused' and result.code == code
    assert result.trace.query is None


def test_incomplete_source_returns_diagnostic_without_a_result(chat):
    _, _, dataset, gateway = chat
    _remove_balance_row(gateway.root / f'{dataset.id}.sqlite3')
    result = _ask(chat, 'Динамика активов за 2026')
    assert result.status == 'error' and result.code == 'invalid_data'
    assert result.trace.query is None

def test_whole_missing_month_is_recorded_without_a_synthetic_value(chat):
    _, _, dataset, gateway = chat
    with closing(sqlite3.connect(gateway.root / f'{dataset.id}.sqlite3')) as db, db:
        db.execute('DELETE FROM balances WHERE period = ?', ('2026-03',))
    result = _ask(chat, 'Динамика активов за 2026')
    assert result.status == 'ok'
    assert result.report.missing_month_ranges == (('2026-03', '2026-03'),)
    assert [row['label'] for row in result.report.rows] == [month for month in MONTHS if month != '2026-03']


def _remove_balance_row(database):
    with closing(sqlite3.connect(database)) as db, db:
        db.execute('DELETE FROM balances WHERE currency = ? AND period = ?', ('RUB', '2026-01'))


def test_web_acceptance_matrix(tmp_path, monkeypatch):
    """Run through Streamlit and print the protocol by case ID with pytest -s."""
    AppTest = pytest.importorskip('streamlit.testing.v1').AppTest
    live = os.getenv('BANK_DATA_LIVE_QA') == '1'
    if live:
        assert os.getenv('DEEPSEEK_API_KEY', '').strip(), 'Configure the provider key before live QA'
    else:
        monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    monkeypatch.setenv('BANK_DATA_HOME', str(tmp_path))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'web_chat.py'), default_timeout=190).run()

    def click(label):
        next(button for button in app.button if button.label == label).click().run()
        assert not app.exception

    click('Создать профиль')
    click('Продолжить')
    history = SQLiteConversationStore(tmp_path / 'chat.sqlite3')
    user_id = app.session_state['user_id']
    dataset, = SQLiteDataGateway(tmp_path / 'data').list_datasets(user_id, deadline=monotonic() + 5)
    database = tmp_path / 'data' / f'{dataset.ref.id}.sqlite3'
    failures = []
    calculation_failures = []

    def ask(case_id, question, *, new_chat=True):
        if new_chat:
            click('Новый чат')
        started = perf_counter()
        app.chat_input[0].set_value(question).run()
        web_ms = round((perf_counter() - started) * 1000)
        assert not app.exception
        turns = history.history(user_id, app.session_state['chat_id'], deadline=monotonic() + 5)
        assert turns[-1].request.question == question
        result = turns[-1].response
        trace = result.trace
        sql = trace.query is not None
        rows = result.report.rows if result.status == 'ok' else ()
        fields = result.fields if result.status == 'clarification' else ()
        code = getattr(result, 'code', None)
        visible_trace = any(expander.label == 'Трассировка' for expander in app.expander)
        print(f'{case_id} | {result.status} {code or fields} | core={trace.elapsed_ms} ms | web={web_ms} ms | '
              f'trace={visible_trace} | SQL={sql} | LLM={trace.llm.calls} | {rows}')
        if not visible_trace or not 0 <= trace.elapsed_ms <= 180_000 or (live and trace.llm.calls < 1):
            failures.append(f'{case_id}: trace, duration or LLM usage')
        if result.status == 'ok':
            table = app.main.dataframe[-1].value.to_dict('records')
            if table != list(rows) or not app.get('plotly_chart'):
                failures.append(f'{case_id}: report table or chart')
        return result

    print(f"QA-01 Streamlit | mode={'DeepSeek' if live else 'local'}")
    for index, (question, labels, values) in enumerate(CALCULATIONS, 1):
        case_id = f'CALC-{index:02}'
        if not _matches(ask(case_id, question), labels, values):
            calculation_failures.append(case_id)
    for index, (question, field, answer, labels, values) in enumerate(CLARIFICATIONS, 1):
        case_id = f'CLAR-{index:02}'
        first = ask(case_id, question)
        second = ask(f'{case_id} reply', answer, new_chat=False)
        if (first.status != 'clarification' or first.fields != (field,) or first.trace.query is not None
                or not _matches(second, labels, values)):
            failures.append(case_id)
    original = database.read_bytes()
    for index, (question, code) in enumerate(REFUSALS, 2):
        case_id = f'REF-{index:02}'
        result = ask(case_id, question)
        if result.status != 'refused' or result.code != code or result.trace.query is not None:
            failures.append(case_id)
    assert database.read_bytes() == original
    _remove_balance_row(database)
    broken = ask('REF-01', 'Динамика активов за 2026')
    if broken.status != 'error' or broken.code != 'invalid_data' or broken.trace.query is not None:
        failures.append('REF-01')
    print(f'Calculations {len(CALCULATIONS) - len(calculation_failures)}/{len(CALCULATIONS)}. '
          f'Differences: {calculation_failures + failures}')
    assert len(calculation_failures) <= (2 if live else 0) and not failures, (calculation_failures, failures)
