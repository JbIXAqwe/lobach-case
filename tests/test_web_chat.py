from contextlib import closing
from dataclasses import replace
from pathlib import Path
from sqlite3 import connect
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

import pytest

from agent.contracts import AgentRequest, PortError
from agent.service import BankDataAgent
from lobach_case.conversation_store import SQLiteConversationStore
from lobach_case.dataset_catalog import SQLiteDataGateway
from lobach_case.local_planner import LocalPlanner


def test_conversation_store_authorizes_replays_and_rejects_stale_writes(tmp_path):
    store = SQLiteConversationStore(tmp_path / 'chat.sqlite3')
    deadline = monotonic() + 5
    user_id, key = store.create_profile(deadline=deadline)
    other_id, other_key = store.create_profile(deadline=deadline)
    chat_id = store.create_chat(user_id, deadline=deadline).conversation_id
    gateway = SQLiteDataGateway(tmp_path / 'data')
    dataset = gateway.create_demo(user_id, deadline=deadline)
    request = AgentRequest(chat_id, 'turn', dataset.id, 'Сравни активы за 2026-01 и 2026-06')
    initial = store.load(user_id, chat_id, deadline=deadline)
    reply = BankDataAgent(LocalPlanner(), gateway, store).ask(request, user_id=user_id)
    assert reply.status == 'ok'

    reopened = SQLiteConversationStore(tmp_path / 'chat.sqlite3')
    assert reopened.authenticate(key, deadline=deadline) == user_id
    assert reopened.authenticate(other_key, deadline=deadline) == other_id
    assert reopened.list_chats(other_id, deadline=deadline) == ()
    assert reopened.save_turn(user_id, request, reply, state=initial, deadline=deadline) == reply
    assert len(reopened.history(user_id, chat_id, deadline=deadline)) == 1
    assert reopened.load(user_id, chat_id, deadline=deadline).revision == 1
    for changed in (replace(request, question='Только RUB'), replace(request, turn_id='another')):
        with pytest.raises(PortError, match='conflict'):
            reopened.save_turn(user_id, changed, reply, state=initial, deadline=deadline)
    with pytest.raises(PortError, match='not_found'):
        reopened.history(other_id, chat_id, deadline=deadline)
    with pytest.raises(PortError, match='not_found'):
        reopened.save_turn(other_id, request, reply, state=initial, deadline=deadline)


def test_web_chat_restores_a_pending_question_and_uses_deepseek_when_configured(monkeypatch):
    AppTest = pytest.importorskip('streamlit.testing.v1').AppTest
    with TemporaryDirectory() as directory:
        monkeypatch.setenv('BANK_DATA_HOME', directory)
        monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
        app_path = str(Path(__file__).resolve().parents[1] / 'web_chat.py')
        first = AppTest.from_file(app_path).run()
        first.button[1].click().run()
        profile_key = first.code[0].value
        first.button[0].click().run()
        first.chat_input[0].set_value('Сравни активы').run()
        assert 'два периода' in first.warning[0].value

        monkeypatch.setenv('DEEPSEEK_API_KEY', 'test-key')
        with patch('agent.llm.DeepSeekAdapter.plan', autospec=True,
                   side_effect=lambda _, request, **kwargs: LocalPlanner().plan(request, **kwargs)) as model:
            second = AppTest.from_file(app_path).run()
            second.text_input[0].set_value(profile_key)
            second.button[0].click().run()
            assert second.warning
            second.chat_input[0].set_value('2026-01 и 2026-06').run()
        assert not second.exception
        assert second.main.dataframe[0].value['value'].tolist() == [2000, 2750]
        assert len(second.get('plotly_chart')) == 1
        next(button for button in second.button if button.label == 'Подготовить HTML').click().run()
        assert len(second.get('download_button')) == 1
        assert not second.exception
        model.assert_called_once()
        assert model.call_args.args[1].pending_plan.metric_id == 'assets'


def test_vovan_demo_shows_calculated_report_and_handles_a_new_question(tmp_path, monkeypatch):
    AppTest = pytest.importorskip('streamlit.testing.v1').AppTest
    monkeypatch.setenv('BANK_DATA_HOME', str(tmp_path))
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'web_chat.py'))
    app.query_params['design'] = 'vovan'
    app.run()

    assert not app.exception
    assert len(app.get('plotly_chart')) == 1
    assert any('1\u202f700 млн ₽' in section.proto.body for section in app.get('html'))
    assert 'SUM' in app.code[0].value
    next(button for button in app.button if button.label == 'Отчёты').click().run()
    assert not app.exception
    assert len(app.selectbox[1].options) == 4
    next(button for button in app.button if button.label == 'Новый диалог').click().run()
    app.chat_input[0].set_value('Сравни активы').run()
    assert 'два периода' in app.warning[0].value
    assert not app.code
    app.chat_input[0].set_value('2026-01 и 2026-06').run()
    assert not app.exception
    assert len(app.get('plotly_chart')) == 1
    assert any('2\u202f750 млн ₽' in section.proto.body for section in app.get('html'))
    assert any('Краткое резюме' in section.proto.body for section in app.get('html'))

    app.chat_input[0].set_value('Динамика прибыли за 2026').run()
    assert 'нет в словаре' in app.error[0].value
    app.chat_input[0].set_value('Сравни активы за 2026-01 и 2026-06').run()
    selector = next(widget for widget in app.selectbox if widget.label == 'Ответ для трассировки')
    selector.select_index(1).run()
    assert 'нет в словаре' in app.error[0].value
    assert any('Отказ' in section.proto.body for section in app.get('html'))
    selector = next(widget for widget in app.selectbox if widget.label == 'Ответ для трассировки')
    selector.select_index(3).run()
    assert 'два периода' in app.warning[0].value
    assert not app.get('plotly_chart')

    app.chat_input[0].set_value('Динамика пассивов за 2026').run()
    assert any('1\u202f975 млн ₽' in section.proto.body for section in app.get('html'))
    selector = next(widget for widget in app.selectbox if widget.label == 'Ответ для трассировки')
    selector.select_index(1).run()
    assert any('2\u202f750 млн ₽' in section.proto.body for section in app.get('html'))
    assert 'WITH periods' in app.code[0].value

    next(button for button in app.button if button.label == 'Новый диалог').click().run()
    with patch.object(SQLiteConversationStore, 'save_turn', side_effect=PortError('history_unavailable')):
        app.chat_input[0].set_value('Динамика активов за 2026').run()
    assert not app.exception
    assert 'Не удалось сохранить' in app.error[0].value
    assert any('Динамика активов за 2026' in section.proto.body for section in app.get('html'))
    assert app.code
    app.chat_input[0].set_value('Динамика активов за 2026').run()
    assert not app.exception and not app.error


def test_vovan_preserves_precision_in_report_numbers():
    pytest.importorskip('streamlit')
    from lobach_case.vovan_ui import _number

    assert _number(9007199254740993) == '9\u202f007\u202f199\u202f254\u202f740\u202f993'
    assert _number(0.004) == '0,004'
    assert _number(-1200.25) == '-1\u202f200,25'


def test_vovan_stops_on_a_corrupted_owned_dataset(tmp_path, monkeypatch):
    AppTest = pytest.importorskip('streamlit.testing.v1').AppTest
    monkeypatch.setenv('BANK_DATA_HOME', str(tmp_path))
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    store = SQLiteConversationStore(tmp_path / 'chat.sqlite3')
    owner, _ = store.create_profile(deadline=monotonic() + 5)
    gateway = SQLiteDataGateway(tmp_path / 'data')
    dataset = gateway.create_demo(owner, deadline=monotonic() + 5)
    database = gateway.root / f'{dataset.id}.sqlite3'
    with closing(connect(database)) as db, db:
        db.execute('DELETE FROM balances WHERE currency = ? AND period = ?', ('RUB', '2026-01'))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'web_chat.py'))
    app.query_params['design'] = 'vovan'
    app.session_state['user_id'] = owner
    app.run()
    app.chat_input[0].set_value('Динамика активов за 2026').run()

    assert not app.exception and not app.code and not app.get('plotly_chart')
    assert 'загрузить исправленный XLSX?' in app.error[0].value
    chat, = store.list_chats(owner, deadline=monotonic() + 5)
    turn, = store.history(owner, chat.conversation_id, deadline=monotonic() + 5)
    assert turn.response.code == 'invalid_data'
    assert turn.response.trace.query is None
