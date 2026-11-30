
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
        template="plotly_dark",
        title_x=0.5,
        paper_bgcolor="#20313C",
        plot_bgcolor="#20313C",
        font=dict(
            family="Inter, Arial, sans-serif",
            color="#EEF6F4",
            size=13,
        ),
        title=dict(
            font=dict(
                size=20,
                color="#EEF6F4",
            ),
        ),
        colorway=[
            "#60DFB4",
            "#7BADEC",
            "#F2C879",
        ],
        margin=dict(
            l=45,
            r=30,
            t=70,
            b=55,
        ),
        hoverlabel=dict(
            bgcolor="#253844",
            font_color="#EEF6F4",
            bordercolor="#60DFB4",
        ),
    )

    if scenario == "comparison":
        figure.update_traces(
            marker_color="#60DFB4",
            textposition="outside",
        )

    elif scenario == "trend":
        figure.update_traces(
            line=dict(
                color="#60DFB4",
                width=3,
            ),
            marker=dict(
                color="#60DFB4",
                size=8,
            ),
        )

    if scenario != "structure":
        figure.update_xaxes(
            type="category",
            gridcolor="#364C57",
            linecolor="#364C57",
            tickfont=dict(color="#9EB2BC"),
        )

        figure.update_yaxes(
            rangemode="tozero",
            gridcolor="#364C57",
            linecolor="#364C57",
            tickfont=dict(color="#9EB2BC"),
        )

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
                font-family: Inter, Arial, sans-serif;
                max-width: 1100px;
                margin: 40px auto;
                padding: 24px;
                background: #14232D;
                color: #EEF6F4;
            }}
            h1, h2 {{
                color: #EEF6F4;
            }}
            h1 {{
                font-size: 32px;
                margin-bottom: 24px;
            }}
            h2 {{
                font-size: 20px;
                margin-top: 28px;
            }}
            p {{
                color: #9EB2BC;
                line-height: 1.6;
            }}
            table {{
                width: 100%;
                border-collapse: collapse;
                background: #20313C;
                border-radius: 12px;
                overflow: hidden;
            }}
            th, td {{
                border-bottom: 1px solid #364C57;
                padding: 14px;
                text-align: left;
                color: #EEF6F4;
            }}
            th {{
                background: #253844;
                color: #60DFB4;
                font-weight: 600;
            }}
            tr:hover td {{
                background: #253844;
            }}
            details {{
                margin-top: 24px;
                padding: 20px;
                border-radius: 12px;
                background: #20313C;
            }}
            summary {{
                color: #60DFB4;
                cursor: pointer;
                font-weight: 600;
            }}
            pre {{
                white-space: pre-wrap;
                overflow-wrap: anywhere;
                background: #0B2028;
                color: #CCF592;
                padding: 20px;
                border-radius: 8px;
                overflow-x: auto;
            }}
            .plotly-graph-div {{
                border-radius: 12px;
                overflow: hidden;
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
