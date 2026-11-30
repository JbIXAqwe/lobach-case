"""Streamlit preview of the Vovan design using the shared agent and stores."""

import os
import sqlite3
from dataclasses import asdict
from decimal import Decimal
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

import streamlit as st
from streamlit import runtime

from agent.contracts import AgentRequest, ReportResponse
from agent.llm import DeepSeekAdapter
from agent.service import BankDataAgent
from lobach_case.conversation_store import SQLiteConversationStore, StoredTurn
from lobach_case.dataset_catalog import SQLiteDataGateway
from lobach_case.local_planner import LocalPlanner
from lobach_case.report_export import export_report, format_period, trend_gap_message
from lobach_case.reports import build_chart, summarize_report


ASSETS = Path(__file__).with_name('vovan_assets')
MONTHS = ('Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
          'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь')
MONTHS_GENITIVE = ('января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
                   'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря')
STAGES = {'catalog': 'Открыт набор данных', 'context': 'Восстановлен контекст',
          'plan': 'Подготовлен план', 'validate': 'Проверен шаблон чтения',
          'sql': 'Выполнен SQL', 'result': 'Проверен результат', 'save': 'Сохранён ответ'}
SAMPLE_CHATS = (
    ('Структура пассивов', ('Покажи структуру пассивов по валютам за 2026-06',)),
    ('Сравнение периодов', ('Сравни активы за 2026-01 и 2026-06',)),
    ('Динамика активов', ('Покажи динамику активов по месяцам за 2026',
                          'Оставь только рублёвые позиции')),
)


def _deadline():
    return monotonic() + 5


def _demo():
    if 'vovan_demo' not in st.session_state:
        directory = TemporaryDirectory(prefix='lobach-vovan-')
        root = Path(directory.name)
        history = SQLiteConversationStore(root / 'chat.sqlite3')
        gateway = SQLiteDataGateway(root / 'data')
        user, _ = history.create_profile(deadline=_deadline())
        dataset = gateway.create_demo(user, deadline=_deadline())
        agent = BankDataAgent(LocalPlanner(), gateway, history)
        for title, questions in SAMPLE_CHATS:
            chat = history.create_chat(user, title=title, deadline=_deadline())
            for question in questions:
                agent.ask(AgentRequest(chat.conversation_id, uuid4().hex, dataset.id, question),
                          user_id=user)
        st.session_state.vovan_demo = directory, history, gateway, user, chat.conversation_id
    return st.session_state.vovan_demo[1:]


def _design():
    css = Path(__file__).with_name('vovan.css').read_text(encoding='utf-8')
    resources = []
    if runtime.exists():
        media = runtime.get_instance().media_file_mgr
        for path in sorted(ASSETS.glob('*.svg')):
            url = media.add(str(path), 'image/svg+xml', f'vovan-{path.stem}')
            resources.append(f'--v-{path.stem}: url("{url}");')
        for name, family, weight in [('onest', 'Onest', '100 900'),
                                     ('ibm-plex-mono', 'IBM Plex Mono', '400')]:
            url = media.add(str(ASSETS / f'{name}.ttf'), 'font/ttf', f'vovan-{name}')
            css += f'@font-face {{font-family:"{family}";src:url("{url}");font-weight:{weight};font-display:swap;}}'
    st.html('<style>:root{' + ''.join(resources) + '}' + css + '</style>')


def _icon(name):
    return f'<span class="v-icon v-{name}" aria-hidden="true"></span>'


def _dataset_label(card):
    return 'Баланс банка' if card.source_name == 'generator' else card.label


def _number(value):
    if type(value) is int:
        number = format(value, ',d')
    elif type(value) is float:
        number = format(Decimal(str(value)), ',f')
        if '.' in number:
            number = number.rstrip('0').rstrip('.')
    else:
        return str(value) if value is not None else '—'
    return number.replace(',', '\u202f').replace('.', ',')


def _month(period):
    if len(period) == 7 and period[:4].isdigit() and period[4] == '-' and period[5:].isdigit():
        month = int(period[5:])
        if 1 <= month <= 12:
            return f'{MONTHS[month - 1]} {period[:4]}'
    return period


def _title(report):
    metric = report.metric
    metric = {'Активы': 'активов', 'Пассивы': 'пассивов'}.get(metric, metric)
    if report.scenario == 'trend':
        return f'Динамика {metric}'
    if report.scenario == 'structure':
        return f'Структура {metric}'
    return f'Сравнение · {report.metric}'


def _growth(first, last):
    with sqlite3.connect(':memory:') as db:
        return db.execute('SELECT ROUND(100.0 * (? - ?) / ABS(?), 1)', (last, first, first)).fetchone()[0]


def _export(response):
    formats = {'csv': 'text/csv', 'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
               'pdf': 'application/pdf'}
    with st.popover('Выгрузить'):
        for fmt, mime in formats.items():
            if st.button(f'Подготовить {fmt.upper()}', key=f'v-prepare-{fmt}'):
                try:
                    data = export_report(response, fmt)
                except ValueError as error:
                    st.error(str(error))
                else:
                    st.session_state.v_export = response.trace.turn_id, fmt, data
            prepared = st.session_state.get('v_export')
            if prepared and prepared[:2] == (response.trace.turn_id, fmt):
                st.download_button(f'Скачать {fmt.upper()}', prepared[2],
                                   f'bank-report.{fmt}', mime, on_click='ignore')


def _report(response):
    report = response.report
    currency = next((item.value for item in response.trace.plan.filters if item.field_id == 'currency'), None)
    description = {'RUB': 'Рублёвые позиции', 'USD': 'Долларовые позиции',
                   'EUR': 'Позиции в евро'}.get(currency, '')
    labels = [str(row['label']) for row in report.rows]
    values = [row['value'] for row in report.rows]
    trend = report.scenario == 'trend'
    period_chart = report.scenario != 'structure'
    unit = 'млн ₽' if report.unit == 'млн руб.' else report.unit
    with st.container(key='v-report'):
        with st.container(key='v-report-header', horizontal=True, vertical_alignment='top'):
            st.html(f'<h2>{escape(_title(report))}</h2><p class="v-muted">'
                    f'{escape(" · ".join(filter(None, (description, unit))))}</p>')
            _export(response)
        if gap_message := trend_gap_message(asdict(report)):
            st.warning(gap_message)
        if period_chart:
            growth_badge = ''
            if len(values) > 1 and values[0] and (growth := _growth(values[0], values[-1])) is not None:
                sign = '+' if growth > 0 else ''
                percentage = f'{sign}{growth:.1f}'.replace('.', ',')
                start_month = _month(labels[0])
                growth_badge = (f'<span class="v-growth">{percentage}%'
                                f' к периоду {escape(start_month)}</span>')
                if trend and labels[0][:4] == labels[-1][:4] and start_month != labels[0]:
                    growth_badge = (f'<span class="v-growth">{percentage}%'
                                    f' с {MONTHS_GENITIVE[int(labels[0][5:]) - 1]}</span>')
            st.html(f'<div class="v-kpi">{escape(_number(values[-1]))} {escape(unit)} {growth_badge}</div>'
                    f'<p class="v-muted">{escape(report.metric)} · {escape(_month(labels[-1]))}</p>')
        chart = build_chart(response)
        chart.update_layout(template='plotly_white', height=190 if period_chart else 280,
                            title=None, dragmode=False, showlegend=False,
                            paper_bgcolor='#ffffff', plot_bgcolor='#ffffff',
                            colorway=['#247654', '#91b9a5', '#d7f58a', '#53786a'],
                            margin=dict(l=56, r=9, t=12, b=26),
                            font=dict(family='Onest, Arial, sans-serif', size=11, color='#536660'))
        if period_chart:
            ticks = [_month(label)[:3] if trend and _month(label) != label else _month(label) for label in labels]
            chart.update_xaxes(title=None, showgrid=False, showline=False, tickvals=labels, ticktext=ticks)
            chart.update_yaxes(title=None, gridcolor='#dce5de', zeroline=False, separatethousands=True,
                               showline=False, fixedrange=True)
            chart.update_layout(separators=',\u202f')
        if trend:
            chart.update_traces(line=dict(color='#247654', width=3),
                                marker=dict(color='white', size=7, line=dict(color='#247654', width=2)),
                                fill='tozeroy', fillgradient=dict(type='vertical', colorscale=[
                                    [0, '#ffffff'], [1, '#b9decd']]))
            chart.update_yaxes(rangemode='normal')
            low, high = min(values), max(values)
            padding = (high - low) * 0.2
            if padding:
                chart.update_yaxes(range=[low - padding, high + padding], autorange=False)
        st.plotly_chart(chart, width='stretch', theme=None, config={'displayModeBar': False},
                        key='vovan-report-chart')
    table = ''.join(
        f'<tr><td>{escape(_month(label) if period_chart else label)}</td><td>{escape(_number(value))}</td></tr>'
        for label, value in zip(labels, values, strict=True)
    )
    st.html(f'<section class="v-card v-table"><div class="v-table-title"><h3>Данные отчёта</h3>'
            f'<span class="v-muted">Строк · {len(labels)}</span></div>'
            f'<table><thead><tr><th>{escape(report.columns[0].label)}</th>'
            f'<th>{escape(report.metric)}, {escape(unit)}</th></tr></thead><tbody>{table}</tbody></table></section>')
    st.html(f'<section class="v-card"><h3>Краткое резюме</h3>'
            f'<p class="v-muted">{escape(summarize_report(response))}</p></section>')


def _trace(response, catalog, dataset, labels):
    status = {'ok': 'Готово', 'clarification': 'Уточнение', 'error': 'Ошибка',
              'no_data': 'Нет данных', 'refused': 'Отказ'}
    badge = f'<span class="v-status">{status[response.status]}</span>' if response else ''
    st.html(f'<div class="v-trace-head"><h2>{_icon("trace")} Трассировка</h2>{badge}</div>')
    if response is None:
        st.html('<p class="v-muted">Здесь появятся план, SQL и время выполнения запроса.</p>')
        return
    trace = response.trace
    if dataset and trace.dataset and trace.dataset.id == dataset.ref.id:
        source = _dataset_label(dataset)
        source_detail = f'{trace.source or dataset.source_name} · {dataset.row_count} строк'
    else:
        source = labels.get(trace.dataset.id, 'Источник запроса') if trace.dataset else 'Источник запроса'
        source_detail = trace.source or '—'
    st.html(f'<div class="v-source"><small>Источник</small><strong>{_icon("file")} {escape(source)}</strong>'
            f'<code>{escape(source_detail)}</code></div>')
    if trace.plan:
        plan = trace.plan
        field_labels = {field.option.id: field.option.label for field in catalog.fields} if catalog else {}
        metrics = {metric.option.id: metric.option.label for metric in catalog.metrics} if catalog else {}
        fields = []
        if plan.metric_id:
            fields.append(('Метрика', metrics.get(plan.metric_id, plan.metric_id)))
        fields.extend((field_labels.get(item.field_id, item.field_id), _number(item.value)) for item in plan.filters)
        if plan.periods:
            fields.append(('Период', ' · '.join(format_period(asdict(p)) for p in plan.periods)))
        elif response.status == 'ok' and plan.time_field_id is None:
            fields.append(('Период', 'Весь доступный набор'))
        if plan.scenario:
            fields.append(('Группировка', {'trend': 'По месяцам', 'comparison': 'По периодам'}.get(
                plan.scenario, field_labels.get(plan.dimension_id, plan.dimension_id or '—'))))
        heading = 'Фильтры' if response.status == 'ok' else 'План запроса'
        st.html(f'<section><h3>{heading}</h3><dl class="v-filters">' +
                ''.join(f'<div><dt>{escape(key)}</dt><dd>{escape(value)}</dd></div>' for key, value in fields)
                + '</dl></section>')
    if trace.formula:
        st.html(f'<section class="v-divider"><h3>Формула</h3><code class="v-formula">{escape(trace.formula)}</code></section>')
    if trace.query:
        with st.container(key='v-sql'):
            st.html('<span class="v-sql-label">SQL</span>')
            st.code(trace.query.sql, language='sql', wrap_lines=True)
            parameters = ' · '.join(_number(p) for p in trace.query.parameters)
            if parameters:
                st.html(f'<code class="v-params">{escape(parameters)}</code>')
    steps = []
    for step in trace.steps:
        label = STAGES[step.stage]
        if step.stage == 'result' and trace.row_count is not None:
            label = f'Возвращено строк · {trace.row_count}'
        icon = _icon('check') if step.status == 'ok' else '<span aria-label="Ошибка">!</span>'
        steps.append(f'<li>{icon}{escape(label)}</li>')
    tokens = (trace.llm.input_tokens or 0) + (trace.llm.output_tokens or 0)
    llm = f'LLM · вызовов {trace.llm.calls}'
    if trace.llm.input_tokens is not None or trace.llm.output_tokens is not None:
        llm += f' · токенов {tokens}'
    sql = next((f'SQL · {step.elapsed_ms} мс' for step in trace.steps if step.stage == 'sql'), 'SQL · —')
    st.html(f'<section><h3>Шаги</h3><ul class="v-steps">{"".join(steps)}</ul></section>'
            f'<section class="v-divider"><h3>Выполнение · {trace.elapsed_ms} мс</h3>'
            f'<div class="v-timing"><span>{sql}</span><span>{llm}</span></div></section>')


def _rail(history, user, chats, chat_id, dataset, total_datasets, guest):
    st.html(f'<div class="v-brand">{_icon("mark")}<strong>Bank Data Agent</strong></div>')
    if st.button('Новый диалог', key='v-new', type='primary', width='stretch'):
        chat = history.create_chat(user, deadline=_deadline())
        st.session_state.v_chat = chat.conversation_id
        st.session_state.v_page = 'chats'
        st.rerun()
    for page, caption in [('chats', 'Диалоги'), ('data', 'Наборы данных'), ('reports', 'Отчёты')]:
        kind = 'primary' if st.session_state.v_page == page else 'secondary'
        if st.button(caption, key=f'v-nav-{page}', type=kind, width='stretch'):
            st.session_state.v_page = page
            st.rerun()
    st.html('<div class="v-recent">Недавние диалоги</div>')
    for chat in chats:
        kind = 'primary' if chat.conversation_id == chat_id else 'secondary'
        if st.button(chat.title, key=f'v-open-{chat.conversation_id}', type=kind, width='stretch'):
            st.session_state.v_chat = chat.conversation_id
            st.session_state.v_page = 'chats'
            st.rerun()
    with st.container(key='v-rail-bottom'):
        if dataset:
            st.html(f'<div class="v-dataset"><small>{_icon("dataset")} Учебные данные</small>'
                    f'<strong>{escape(_dataset_label(dataset))}</strong>'
                    f'<small>{dataset.row_count} строк · наборов {total_datasets}</small></div>')
        st.html('<div class="v-profile"><span>А</span><div><strong>Аналитик</strong>'
                '<small>Учебный контур</small></div></div>')
        if st.button('Войти в профиль' if guest else 'Выйти из профиля', key='v-account', width='stretch'):
            st.session_state.pop('user_id', None)
            st.session_state.v_login = guest
            st.rerun()


def _last_reports(history, user, chats):
    return {turn.response.trace.turn_id: (chat.title, turn.response)
            for chat in chats
            for turn in history.history(user, chat.conversation_id, deadline=_deadline())
            if isinstance(turn.response, ReportResponse)}


def render(history, gateway, *, login, import_upload, render_import, render_dictionary):
    _design()
    if st.session_state.get('v_login') and 'user_id' not in st.session_state:
        st.title('Bank Data Agent')
        if st.button('Вернуться к демонстрации'):
            st.session_state.v_login = False
            st.rerun()
        login(history, gateway)
    guest = 'user_id' not in st.session_state
    if guest:
        history, gateway, user, initial_chat = _demo()
    else:
        user = login(history, gateway)
        st.session_state.v_login = False
        initial_chat = None
    chats = history.list_chats(user, deadline=_deadline())
    if not chats:
        chats = (history.create_chat(user, deadline=_deadline()),)
    chat_id = st.session_state.get('v_chat', initial_chat)
    if chat_id not in {card.conversation_id for card in chats}:
        chat_id = chats[0].conversation_id
    st.session_state.setdefault('v_page', 'chats')
    page = st.session_state.v_page
    turns = history.history(user, chat_id, deadline=_deadline())
    recent_key = f'v-returned-turn-{user}-{chat_id}'
    unsaved = st.session_state.get(recent_key)
    if unsaved and any(turn.request.turn_id == unsaved.request.turn_id for turn in turns):
        del st.session_state[recent_key]
        unsaved = None
    if unsaved:
        turns = (*turns, unsaved)
    datasets = {card.ref.id: card for card in gateway.list_datasets(user, deadline=_deadline())}
    labels = {key: _dataset_label(card) for key, card in datasets.items()}
    last = turns[-1] if turns else None
    dataset_key = f'v-dataset-{user}-{chat_id}'
    import_key = f'v-import-{user}'
    imported = st.session_state.pop(f'{import_key}-select', None)
    if imported in datasets:
        st.session_state[dataset_key] = imported
    preferred = st.session_state.get(dataset_key, last.request.dataset_id if last else None)
    dataset_id = preferred if preferred in datasets else next(iter(datasets), None)
    dataset = datasets.get(dataset_id)
    active_turn = last

    with st.container(key='v-grid'):
        nav, center, right = st.columns([226, 860, 354], gap=None)
        with nav, st.container(key='v-rail'):
            _rail(history, user, chats, chat_id, dataset, len(datasets), guest)
        trace_panel = right.container(key='v-trace')
        with trace_panel:
            if page == 'chats' and len(turns) > 1:
                earlier = {turn.request.turn_id: turn for turn in reversed(turns[:-1])}
                with st.expander('История ответов'):
                    choice = st.selectbox('Ответ для трассировки', ('', *earlier),
                                          format_func=lambda key: earlier[key].request.question if key else 'Последний ответ',
                                          key=f'v-trace-history-{chat_id}-{last.request.turn_id}')
                    if choice:
                        active_turn = earlier[choice]
        response = active_turn.response if active_turn else None
        with center, st.container(key='v-main'):
            breadcrumb = {'chats': 'Диалоги', 'data': 'Наборы данных', 'reports': 'Отчёты'}[page]
            with st.container(key='v-breadcrumb', horizontal=True, vertical_alignment='center'):
                selected = f'<b>{escape(labels[dataset_id])}</b>' if dataset_id else ''
                st.html(f'<div class="v-path">{breadcrumb} <span>/</span> {selected}</div>')
                if datasets:
                    dataset_id = st.selectbox('Активный набор', datasets, format_func=labels.__getitem__,
                                              index=list(datasets).index(dataset_id), key=dataset_key,
                                              label_visibility='collapsed', width=190)
            with st.container(key='v-body'):
                if page == 'data':
                    st.html('<h1>Наборы данных</h1>')
                    schema = st.selectbox('Схема XLSX', ['Банковские балансы', 'Другая учебная таблица'])
                    uploaded = st.file_uploader('Загрузить синтетический XLSX', type=['xlsx'])
                    if st.button('Проверить и импортировать', disabled=uploaded is None):
                        diagnostic = import_upload(
                            gateway, user, uploaded, balances=schema == 'Банковские балансы')
                        st.session_state[import_key] = diagnostic
                        if diagnostic['status'] == 'ok':
                            st.session_state[f'{import_key}-select'] = diagnostic['dataset_id']
                            st.rerun()
                    if import_key in st.session_state:
                        render_import(st.session_state[import_key])
                    if dataset_id:
                        render_dictionary(gateway, user, dataset_id)
                    response = None
                elif page == 'reports':
                    st.html('<h1>Отчёты</h1>')
                    reports = _last_reports(history, user, chats)
                    selected = st.selectbox('Отчёт из истории', reports, format_func=lambda key: (
                        f'{reports[key][0]} · {_title(reports[key][1].report)}'), disabled=not reports)
                    response = reports[selected][1] if selected else None
                    if response:
                        _report(response)
                    else:
                        st.info('Выполни аналитический запрос, чтобы здесь появился отчёт.')
                else:
                    subtitle = ''
                    if isinstance(response, ReportResponse):
                        if response.report.scenario == 'trend' and len(response.report.rows) > 1:
                            start, end = (_month(str(row['label'])) for row in
                                          (response.report.rows[0], response.report.rows[-1]))
                            if start[-4:] == end[-4:]:
                                start = start[:-5]
                            subtitle = f'{_title(response.report)} · {start} — {end}'
                        else:
                            subtitle = _title(response.report)
                    st.html('<h1>Анализ портфеля</h1>'
                            f'<p class="v-subtitle">{escape(subtitle or "Задайте вопрос о выбранном наборе")}</p>')
                    visible_turns = turns[-2:]
                    if active_turn is not last:
                        st.caption('Просмотр ответа из истории')
                        visible_turns = (active_turn,)
                    for turn in visible_turns:
                        st.html(f'<div class="v-user"><span><b>Вы</b> {escape(turn.request.question)}</span></div>')
                    if isinstance(response, ReportResponse):
                        _report(response)
                    elif response:
                        (st.warning if response.status == 'clarification' else st.error)(response.message)
                    if unsaved is not None and active_turn is unsaved:
                        st.caption('Ответ доступен до конца сеанса. Вопрос можно отправить снова.')
            if page == 'chats':
                with st.container(key='v-compose'):
                    question = st.chat_input('Задайте вопрос о данных…', key='v-question',
                                             max_chars=4000, disabled=dataset_id is None)
                if question and question.strip() and dataset_id:
                    online = bool(os.getenv('DEEPSEEK_API_KEY', '').strip())
                    request = AgentRequest(chat_id, uuid4().hex, dataset_id, question.strip())
                    with st.spinner('Готовим ответ…'):
                        result = BankDataAgent(DeepSeekAdapter() if online else LocalPlanner(), gateway, history).ask(
                            request, user_id=user)
                    st.session_state[recent_key] = StoredTurn(request, result)
                    st.rerun()
        with trace_panel:
            ref = response.trace.dataset if response else None
            source_card = datasets.get(ref.id) if ref else None
            catalog = gateway.get_catalog(user, ref.id, deadline=_deadline()) if source_card and source_card.ref == ref else None
            _trace(response, catalog, source_card, labels)
