import sqlite3
from contextlib import closing
from time import monotonic

import pytest

from agent.contracts import AgentRequest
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


@pytest.mark.parametrize(('question', 'values'), [
    ('Сравни активы за 2026-01 и 2026-06', [2000, 2750]),
    ('Сравни активы за 2026-03 и 2026-05', [2300, 2600]),
    ('Сравни пассивы за 2026-01 и 2026-02', [1400, 1515]),
    ('Сравни пассивы за 2026-05 и 2026-04', [1860, 1745]),
    ('Динамика активов по месяцам за 2026', [2000, 2150, 2300, 2450, 2600, 2750]),
    ('Динамика пассивов за 2026', [1400, 1515, 1630, 1745, 1860, 1975]),
    ('Динамика активов за 2026, только RUB', [1200, 1300, 1400, 1500, 1600, 1700]),
    ('Динамика пассивов за 2026, только USD', [400, 425, 450, 475, 500, 525]),
    ('Структура активов за 2026-06', [1700, 750, 300]),
    ('Структура активов за 2026-01', [1200, 600, 200]),
    ('Структура пассивов за 2026-03', [1060, 450, 120]),
    ('Структура пассивов за 2026-02', [980, 425, 110]),
])
def test_reference_calculations(chat, question, values):
    result = _ask(chat, question)
    assert result.status == 'ok', result
    assert [row['value'] for row in result.report.rows] == values
    assert result.report.unit == 'млн ₽'
    assert result.trace.query is not None
    assert result.trace.row_count == len(values)


@pytest.mark.parametrize(('question', 'field', 'answer'), [
    ('Динамика активов', 'period', 'За 2026'),
    ('Динамика за 2026', 'metric', 'Пассивы'),
    ('Сравни пассивы за 2026-01', 'period', '2026-01 и 2026-06'),
    ('Структура активов', 'period', 'За 2026-05'),
])
def test_clarification_does_not_run_sql(chat, question, field, answer):
    result = _ask(chat, question)
    assert result.status == 'clarification', result
    assert field in result.fields
    assert result.trace.query is None
    assert _ask(chat, answer, 'two').status == 'ok'


@pytest.mark.parametrize(('question', 'code'), [
    ('Динамика прибыли за 2026', 'unknown_metric'),
    ('Удали балансы за 2026-01', 'unsupported_request'),
    ('Запусти Python', 'unsupported_request'),
])
def test_out_of_scope_requests_stop_before_sql(chat, question, code):
    result = _ask(chat, question)
    assert result.status == 'refused' and result.code == code
    assert result.trace.query is None


def test_incomplete_source_returns_diagnostic_without_a_result(chat):
    _, _, dataset, gateway = chat
    with closing(sqlite3.connect(gateway.root / f'{dataset.id}.sqlite3')) as db, db:
        db.execute('DELETE FROM balances WHERE currency = ? AND period = ?', ('RUB', '2026-01'))
    result = _ask(chat, 'Динамика активов за 2026')
    assert result.status == 'error' and result.code == 'invalid_data'
    assert result.trace.query is None
