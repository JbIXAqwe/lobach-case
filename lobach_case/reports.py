
import json
from html import escape
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go


SCENARIO_NAMES = {
    "comparison": "Сравнение периодов",
    "trend": "Динамика по месяцам",
    "structure": "Структура по валютам",
}


def get_report(result: dict) -> dict:
    """Получение успешного отчёта агента."""
    if result.get("status") != "ok":
        raise ValueError(
            "Нельзя построить отчёт: запрос не выполнен."
        )

    report = result["report"]

    if report["scenario"] not in SCENARIO_NAMES:
        raise ValueError("Неизвестный тип отчёта.")

    if not report["rows"]:
        raise ValueError("Отчёт не содержит данных.")

    return report


def build_table(result: dict) -> pd.DataFrame:
    """Преобразование результата агента в таблицу."""
    report = get_report(result)

    return pd.DataFrame(
        report["rows"],
        columns=["label", "value"],
    )


def build_chart(result: dict) -> go.Figure:
    """Построение графика по типу отчёта."""
    report = get_report(result)
    table = build_table(result)

    scenario = report["scenario"]
    metric = report["metric"]
    unit = report["unit"]

    title = f"{SCENARIO_NAMES[scenario]}: {metric}"

    labels = {
        "label": (
            "Валюта"
            if scenario == "structure"
            else "Период"
        ),
        "value": f"{metric}, {unit}",
    }

    if scenario == "comparison":
        figure = px.bar(
            table,
            x="label",
            y="value",
            text="value",
            title=title,
            labels=labels,
        )

    elif scenario == "trend":
        figure = px.line(
            table,
            x="label",
            y="value",
            markers=True,
            title=title,
            labels=labels,
        )

    else:
        figure = px.pie(
            table,
            names="label",
            values="value",
            hole=0.4,
            title=title,
            labels=labels,
        )

        figure.update_traces(
            textinfo="label+value",
            hovertemplate=(
                "%{label}: %{value} "
                + unit
                + "<extra></extra>"
            ),
        )

    figure.update_layout(
        template="plotly_white",
        title_x=0.5,
    )

    if scenario != "structure":
        figure.update_xaxes(type="category")
        figure.update_yaxes(rangemode="tozero")

    return figure


def save_report(
    result: dict,
    output_path: str | Path,
) -> Path:
    """Сохранение самостоятельного HTML-отчёта."""
    report = get_report(result)
    table = build_table(result)
    figure = build_chart(result)

    output_path = Path(output_path)
    output_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    scenario = SCENARIO_NAMES[report["scenario"]]
    metric = report["metric"]
    unit = report["unit"]
    periods = ", ".join(report["periods"])
    currency = report["currency"] or "Все валюты"

    title = escape(f"{scenario}: {metric}")

    table = table.rename(
        columns={
            "label": (
                "Валюта"
                if report["scenario"] == "structure"
                else "Период"
            ),
            "value": f"Значение, {unit}",
        }
    )

    table_html = table.to_html(
        index=False,
        escape=True,
    )

    chart_html = figure.to_html(
        full_html=False,
        include_plotlyjs=True,
    )

    trace = escape(
        json.dumps(
            result.get("trace", {}),
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )

    html = f"""
    <!DOCTYPE html>
    <html lang="ru">
    <head>
        <meta charset="UTF-8">
        <title>{title}</title>
        <style>
            body {{
                font-family: Arial, sans-serif;
                max-width: 1100px;
                margin: 40px auto;
                padding: 20px;
                color: #1e293b;
                background: #f8fafc;
            }}
            table {{
                width: 100%;
                border-collapse: collapse;
                background: white;
            }}
            th, td {{
                border: 1px solid #cbd5e1;
                padding: 12px;
                text-align: left;
            }}
            th {{
                background: #e2e8f0;
            }}
            pre {{
                white-space: pre-wrap;
                overflow-wrap: anywhere;
                background: #e2e8f0;
                padding: 20px;
            }}
        </style>
    </head>
    <body>
        <h1>{title}</h1>

        <p>Метрика: {escape(metric)}</p>
        <p>Запрошенный период: {escape(periods)}</p>
        <p>Фильтр: {escape(currency)}</p>
        <p>Единицы: {escape(unit)}</p>

        <h2>График</h2>
        {chart_html}

        <h2>Таблица результатов</h2>
        {table_html}

        <details>
            <summary>Трассировка агента</summary>
            <pre>{trace}</pre>
        </details>
    </body>
    </html>
    """

    output_path.write_text(
        html,
        encoding="utf-8",
    )

    return output_path
