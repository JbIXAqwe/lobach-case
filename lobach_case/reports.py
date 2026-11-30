
"""Tables, charts and HTML reports built from calculated agent responses."""

import json
from dataclasses import asdict
from html import escape
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from agent.contracts import ReportResponse
from .report_export import format_period, trend_gap_message, trend_gap_ranges

SCENARIO_NAMES = {
    "comparison": "Сравнение периодов",
    "trend": "Динамика по месяцам",
    "structure": "Структура",
}


def _payload(result: ReportResponse | dict) -> dict:
    return asdict(result) if isinstance(result, ReportResponse) else result


def get_report(result: ReportResponse | dict) -> dict:
    """Получение успешного отчёта агента."""
    result = _payload(result)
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


def summarize_report(result: ReportResponse | dict) -> str:
    """Describe the verified rows without inventing a cause or an extra result."""
    report = get_report(result)
    rows = report['rows']
    metric, unit = report['metric'], report['unit']

    def observation(row: dict) -> str:
        value = str(row['value']).replace('.', ',')
        return f"{row['label']} — {value} {unit}"

    if report['scenario'] == 'structure':
        peak = max(rows, key=lambda row: row['value'])
        tied = [str(row['label']) for row in rows if row['value'] == peak['value']]
        value = str(peak['value']).replace('.', ',')
        return f'{metric}. Максимальное значение — {value} {unit}. Категории — {", ".join(tied)}.'
    first = observation(rows[0])
    if len(rows) == 1:
        return f'{metric}. В отчёте одна точка. {first}.'
    last = observation(rows[-1])
    if report['scenario'] == 'comparison':
        return f'{metric}. Первый период — {first}. Второй период — {last}.'
    return f'{metric}. Начало ряда — {first}. Конец ряда — {last}.'


def build_table(result: ReportResponse | dict) -> pd.DataFrame:
    """Преобразование результата агента в таблицу."""
    report = get_report(result)

    return pd.DataFrame(
        report["rows"],
        columns=["label", "value"],
    )


def _label_name(report: dict) -> str:
    for column in report.get("columns", ()):
        if column["key"] == "label":
            return column["label"]
    return "Валюта" if report["scenario"] == "structure" else "Период"


def build_chart(result: ReportResponse | dict) -> go.Figure:
    """Построение графика по типу отчёта."""
    report = get_report(result)
    table = build_table(result)

    scenario = report["scenario"]
    metric = report["metric"]
    unit = report["unit"]

    title = f"{SCENARIO_NAMES[scenario]} · {escape(metric)}"

    labels = {
        "label": escape(_label_name(report)),
        "value": f"{escape(metric)}, {escape(unit)}",
    }

    pie = scenario == "structure" and table["value"].ge(0).all() and table["value"].gt(0).any()
    if scenario == "comparison" or (scenario == "structure" and not pie):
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
        gaps = trend_gap_ranges(report)
        if gaps:
            observed = zip(table["label"], table["value"], strict=True)
            points = sorted((*observed, *((start, None) for start, _ in gaps)))
            figure.update_traces(x=[x for x, _ in points], y=[y for _, y in points], connectgaps=False)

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
                + escape(unit)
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

    if scenario == "comparison" or (scenario == "structure" and not pie):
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

    if not pie:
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



def render_report(result: ReportResponse | dict) -> str:
    """Build an HTML document with the graph, table, filters and trace."""
    result = _payload(result)
    report = get_report(result)
    table = build_table(result)
    figure = build_chart(result)

    scenario = SCENARIO_NAMES[report["scenario"]]
    metric = report["metric"]
    unit = report["unit"]
    trace_data = result.get("trace", {})
    plan = trace_data.get("plan")
    if isinstance(plan, dict) and "periods" in plan and "filters" in plan:
        periods = ", ".join(format_period(period) for period in plan["periods"]) or "Весь доступный набор"
        filters = ", ".join(f"{item['field_id']} = {item['value']}" for item in plan["filters"]) or "Без фильтров"
    else:
        periods = ", ".join(report["periods"])
        filters = report["currency"] or "Все валюты"

    title = escape(f"{scenario}: {metric}")
    gap_message = trend_gap_message(report)
    coverage = f'<p>{escape(gap_message)}</p>' if gap_message else ''

    table = table.rename(
        columns={
            "label": _label_name(report),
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
            trace_data,
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )

    return f"""\
    <!DOCTYPE html>
    <html lang="ru">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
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
        <p>Фильтр: {escape(filters)}</p>
        <p>Единицы: {escape(unit)}</p>
        {coverage}

        <h2>Краткое резюме</h2>
        <p>{escape(summarize_report(result))}</p>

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


def save_report(result: ReportResponse | dict, output_path: str | Path) -> Path:
    """Save a standalone report with its interactive chart."""
    html = render_report(result)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")
    return output_path
