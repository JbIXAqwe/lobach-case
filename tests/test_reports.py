
import pytest

from lobach_case.agent import AgentSession
from lobach_case.data import seed_database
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

