
from contextlib import closing
from dataclasses import replace
from sqlite3 import connect

import pytest

from agent.contracts import AgentRequest
from agent.demo import DEMO_DATASET, DemoConversationStore, DemoDataGateway
from agent.service import BankDataAgent
from lobach_case.agent import AgentSession
from lobach_case.data import seed_database
from lobach_case.local_planner import LocalPlanner
from lobach_case.reports import (
    build_table,
    build_chart,
    save_report,
)


@pytest.fixture
def agent(tmp_path):
    database = tmp_path / "test.sqlite3"
    seed_database(database)
    return AgentSession(database)


def test_comparison(agent):
    result = agent.ask(
        "Сравни активы за 2026-01 и 2026-06"
    )

    table = build_table(result)
    chart = build_chart(result)

    assert table["label"].tolist() == [
        "2026-01", "2026-06"
    ]

    assert table["value"].tolist() == [
        2000, 2750
    ]

    assert chart.data[0].type == "bar"
    assert list(chart.data[0].y) == [2000, 2750]


def test_trend(agent):
    result = agent.ask(
        "Покажи динамику активов по месяцам за 2026"
    )

    table = build_table(result)
    chart = build_chart(result)

    expected = [
        2000, 2150, 2300,
        2450, 2600, 2750,
    ]

    assert table["value"].tolist() == expected
    assert chart.data[0].type == "scatter"
    assert list(chart.data[0].y) == expected

def test_trend_shows_a_gap_without_adding_a_value_to_the_table(agent, tmp_path):
    with closing(connect(agent.database)) as db, db:
        db.execute("DELETE FROM balances WHERE period = '2026-03'")
    result = agent.ask('Динамика активов за 2026')
    chart = build_chart(result)
    assert chart.data[0].x[2] == '2026-03'
    assert chart.data[0].y[2] is None
    assert chart.data[0].connectgaps is False
    assert '2026-03' not in build_table(result)['label'].tolist()
    report = save_report(result, tmp_path / 'gap.html').read_text(encoding='utf-8')
    assert 'В ряду есть месяцы без данных — 2026-03.' in report


def test_structure(agent):
    result = agent.ask(
        "Покажи структуру активов по валютам за 2026-06"
    )

    table = build_table(result)
    chart = build_chart(result)

    expected = {
        "RUB": 1700,
        "USD": 750,
        "EUR": 300,
    }

    assert dict(
        zip(table["label"], table["value"])
    ) == expected

    assert chart.data[0].type == "pie"

    assert dict(
        zip(
            chart.data[0].labels,
            chart.data[0].values,
        )
    ) == expected


@pytest.mark.parametrize(
    "question",
    [
        "Сравни активы за 2026-01 и 2026-06",
        "Покажи динамику активов по месяцам за 2026",
        "Покажи структуру активов по валютам за 2026-06",
    ],
)
def test_save_report(agent, tmp_path, question):
    result = agent.ask(question)

    path = save_report(
        result,
        tmp_path / "report.html",
    )

    assert path.exists()

    content = path.read_text(encoding="utf-8")

    assert "Активы" in content
    assert "млн ₽" in content
    assert "Все валюты" in content
    assert "Трассировка агента" in content
    assert "SELECT" in content

    for period in result["report"]["periods"]:
        assert period in content

    for row in result["report"]["rows"]:
        assert str(row["label"]) in content
        assert str(row["value"]) in content


def test_currency_filter(agent, tmp_path):
    agent.ask(
        "Сравни активы за 2026-01 и 2026-06"
    )

    result = agent.ask("Только USD")

    table = build_table(result)

    assert table["value"].tolist() == [600, 750]
    assert result["report"]["currency"] == "USD"

    path = save_report(
        result,
        tmp_path / "filtered.html",
    )

    content = path.read_text(encoding="utf-8")
    assert "Фильтр: USD" in content


@pytest.mark.parametrize(
    "status",
    ["clarification", "refused", "no_data"],
)
def test_invalid_result(status):
    with pytest.raises(ValueError):
        build_chart({"status": status})


def test_html_from_agent_contract_uses_effective_filters_and_units(tmp_path):
    database = tmp_path / 'balances.sqlite3'
    seed_database(database)
    service = BankDataAgent(LocalPlanner(), DemoDataGateway(database, owner='demo'), DemoConversationStore())
    response = service.ask(AgentRequest('chat', 'one', DEMO_DATASET.id,
                                        'Динамика активов за 2026, только RUB'), user_id='demo')
    assert response.status == 'ok'
    assert list(build_chart(response).data[0].y) == [1200, 1300, 1400, 1500, 1600, 1700]
    html = save_report(response, tmp_path / 'report.html').read_text(encoding='utf-8')
    assert '2026-01-01 — 2026-12-31' in html
    assert 'metric = assets, currency = RUB' in html
    assert 'млн ₽' in html and 'SELECT' in html

    structure = service.ask(AgentRequest('chat', 'two', DEMO_DATASET.id,
                                         'Структура активов за 2026-06'), user_id='demo')
    signed_rows = ({'label': 'RUB', 'value': -20}, {'label': 'USD', 'value': 60})
    signed = replace(structure, report=replace(structure.report, rows=signed_rows))
    chart = build_chart(signed)
    assert chart.data[0].type == 'bar' and list(chart.data[0].y) == [-20, 60]
