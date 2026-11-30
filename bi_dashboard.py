
"""BI-01: standalone analytics dashboard using synthetic SQLite data."""

import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

import plotly.graph_objects as go
import streamlit as st

from lobach_case.data import seed_database


BG = "#14232D"
SURFACE = "#20313C"
ACCENT = "#60DFB4"
TEXT = "#EEF6F4"
COLORS = ["#60DFB4", "#60A5FA", "#FBBF72", "#C4A1FF"]

TREND_SQL = """
SELECT period, SUM(amount_rub_m) AS total
FROM balances
WHERE metric = ?
GROUP BY period
ORDER BY period
"""

COMPARE_SQL = """
SELECT currency, SUM(amount_rub_m) AS total
FROM balances
WHERE metric = ? AND period = ?
GROUP BY currency
ORDER BY total DESC
"""

st.set_page_config(
    page_title="Bank Data Agent | BI",
    page_icon="📊",
    layout="wide",
)

st.markdown(
    """
    <style>
    .stApp { background-color: #14232D; color: #EEF6F4; }
    [data-testid="stSidebar"] { background-color: #0E1C25; }
    [data-testid="stMetric"] {
        background: #20313C;
        padding: 18px;
        border: 1px solid #364C57;
        border-radius: 12px;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def style_chart(fig):
    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor=SURFACE,
        plot_bgcolor=SURFACE,
        font_color=TEXT,
        margin=dict(l=25, r=25, t=45, b=25),
        legend_title_text="",
    )
    return fig


st.title("📊 BI-дашборд")
st.caption("Bank Data Agent · Dark Analytics · Синтетические данные")

# Each Streamlit rerun creates a temporary, isolated demo database.
with TemporaryDirectory(prefix="lobach-bi-") as folder:
    db_path = Path(folder) / "demo.sqlite3"
    seed_database(db_path)

    with sqlite3.connect(db_path) as conn:
        metrics = [
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT metric FROM balances ORDER BY metric"
            )
        ]
        periods = [
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT period FROM balances ORDER BY period"
            )
        ]

        if not metrics or not periods:
            st.warning("В демонстрационной базе нет данных.")
            st.stop()

        with st.sidebar:
            st.header("Фильтры BI")
            selected_metric = st.selectbox("Показатель", metrics)
            selected_period = st.selectbox(
                "Период",
                periods,
                index=len(periods) - 1,
            )
            st.divider()
            st.caption("Источник: синтетическая SQLite-база")
            st.caption("Единицы: млн ₽")

        trend = conn.execute(
            TREND_SQL, (selected_metric,)
        ).fetchall()

        comparison = conn.execute(
            COMPARE_SQL, (selected_metric, selected_period)
        ).fetchall()

    selected_total = sum(value for _, value in comparison)
    first_total = trend[0][1]
    last_total = trend[-1][1]

    kpi1, kpi2, kpi3 = st.columns(3)
    kpi1.metric("Показатель за выбранный период", f"{selected_total:,.0f} млн ₽")
    kpi2.metric("Первый период", f"{first_total:,.0f} млн ₽")
    kpi3.metric(
        "Изменение за весь период",
        f"{last_total - first_total:+,.0f} млн ₽",
    )

    st.subheader("Динамика показателя")

    trend_fig = go.Figure()
    trend_fig.add_trace(
        go.Scatter(
            x=[period for period, _ in trend],
            y=[value for _, value in trend],
            mode="lines+markers",
            line=dict(color=ACCENT, width=3),
            marker=dict(size=9),
            name=selected_metric,
        )
    )
    trend_fig.update_yaxes(title_text="млн ₽")
    st.plotly_chart(
        style_chart(trend_fig),
        width="stretch",
    )

    left, right = st.columns(2)

    currencies = [currency for currency, _ in comparison]
    values = [value for _, value in comparison]

    with left:
        st.subheader("Сравнение валют")
        bar_fig = go.Figure(
            go.Bar(
                x=currencies,
                y=values,
                marker_color=COLORS[:len(currencies)],
            )
        )
        bar_fig.update_yaxes(title_text="млн ₽")
        st.plotly_chart(
            style_chart(bar_fig),
            width="stretch",
        )

    with right:
        st.subheader("Структура по валютам")
        pie_fig = go.Figure(
            go.Pie(
                labels=currencies,
                values=values,
                hole=0.55,
                marker=dict(
                    colors=COLORS[:len(currencies)]
                ),
            )
        )
        st.plotly_chart(
            style_chart(pie_fig),
            width="stretch",
        )

    st.subheader("Результаты SQL")
    st.dataframe(
        [
            {"Валюта": currency, "Сумма, млн ₽": value}
            for currency, value in comparison
        ],
        width="stretch",
        hide_index=True,
    )

    with st.expander("Показать SQL-запросы и параметры"):
        st.markdown("**Динамика**")
        st.code(TREND_SQL, language="sql")
        st.write("Параметры:", (selected_metric,))

        st.markdown("**Сравнение и структура**")
        st.code(COMPARE_SQL, language="sql")
        st.write(
            "Параметры:",
            (selected_metric, selected_period),
        )

    st.caption(
        "Расчёты выполнены SQL-запросами к SQLite. "
        "Все данные демонстрационные."
    )
