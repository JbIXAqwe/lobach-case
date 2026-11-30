"""Streamlit entry point for the persistent chat and the Vovan preview."""

import os
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

import streamlit as st

from agent.contracts import AgentRequest, PortError
from agent.llm import DeepSeekAdapter
from agent.service import BankDataAgent
from lobach_case.conversation_store import SQLiteConversationStore
from lobach_case.dataset_catalog import SQLiteDataGateway
from lobach_case.local_planner import LocalPlanner
from lobach_case.report_export import format_period, trend_gap_message
from lobach_case.reports import build_chart, render_report, summarize_report
from lobach_case.xlsx_import import MAX_FILE_BYTES


@st.cache_resource
def storage(root: Path):
    return SQLiteConversationStore(root / 'chat.sqlite3'), SQLiteDataGateway(root / 'data')


def login(history, gateway):
    if 'user_id' not in st.session_state:
        with st.form('profile_login', clear_on_submit=True):
            key = st.text_input('Ключ профиля', type='password', max_chars=128)
            sign_in = st.form_submit_button('Войти')
        if sign_in:
            user_id = history.authenticate(key, deadline=monotonic() + 5)
            if user_id is not None:
                st.session_state.user_id = user_id
                st.rerun()
            st.error('Ключ профиля не найден.')
        if st.button('Создать профиль'):
            user_id, key = history.create_profile(deadline=monotonic() + 5)
            gateway.create_demo(user_id, deadline=monotonic() + 15)
            st.session_state.user_id, st.session_state.new_profile_key = user_id, key
            st.rerun()
        st.stop()

    if 'new_profile_key' in st.session_state:
        st.write('Сохрани ключ профиля, чтобы открыть свои чаты после закрытия браузера.')
        st.code(st.session_state.new_profile_key, language=None)
        if st.button('Продолжить'):
            del st.session_state.new_profile_key
            st.rerun()
        st.stop()
    return st.session_state.user_id


def import_upload(gateway, user_id, uploaded, *, balances):
    if uploaded.size > MAX_FILE_BYTES or not uploaded.name.lower().endswith('.xlsx'):
        return {'status': 'error', 'issues': [{'message': 'Нужен XLSX размером до 20 МБ.'}]}
    name = uploaded.name.replace('\\', '/').split('/')[-1][:160]
    with TemporaryDirectory(prefix='lobach-upload-') as directory:
        path = Path(directory) / 'source.xlsx'
        path.write_bytes(uploaded.getvalue())
        result = gateway.import_dataset(user_id, path, balances=balances, source_name=name, deadline=monotonic() + 60)
        for issue in result['issues']:
            issue['message'] = ('Не удалось сохранить набор.' if issue.get('code') == 'database_error'
                                else issue['message'].replace(str(path), 'XLSX'))
        return result


def render_import(diagnostic):
    if diagnostic['status'] == 'ok':
        st.success('Импорт завершён.')
    else:
        st.error('Набор не импортирован.')
    if 'row_count' in diagnostic:
        st.write({label: diagnostic[key] for label, key in [
            ('Строк', 'row_count'), ('Столбцов', 'column_count'),
            ('Пропусков', 'missing_count'), ('Дубликатов', 'duplicate_count')]})
    if diagnostic.get('columns'):
        st.dataframe([{k: field[k] for k in ('name', 'type', 'missing')} for field in diagnostic['columns']])
    for issue in diagnostic.get('issues', []):
        st.text(issue['message'])
    if diagnostic['status'] != 'ok':
        st.info('Можете исправить указанные ошибки и загрузить файл снова или выбрать другой набор?')


def render_response(response):
    status = response['status']
    trace = response['trace']
    if status == 'ok':
        report = response['report']
        st.text(f"{report['metric']} · {report['unit']}")
        if gap_message := trend_gap_message(report):
            st.warning(gap_message)
        st.text(summarize_report(response))
        plan = trace['plan']
        periods = ', '.join(format_period(p) for p in plan['periods']) or 'Весь доступный набор'
        st.text(f'Периоды · {periods}')
        if plan['filters']:
            filters = ', '.join(f"{f['field_id']} = {f['value']}" for f in plan['filters'])
            st.text(f'Фильтры · {filters}')
        st.dataframe(report['rows'], hide_index=True, column_config={
            column['key']: column['label'] for column in report['columns']
        })
        turn_id = trace['turn_id']
        with st.expander('График и HTML-отчёт'):
            st.plotly_chart(build_chart(response), key=f'chart_{turn_id}')
            if st.button('Подготовить HTML', key=f'prepare_{turn_id}'):
                st.session_state.html_report = (turn_id, render_report(response))
            prepared = st.session_state.get('html_report')
            if prepared and prepared[0] == turn_id:
                st.download_button('Скачать HTML', prepared[1], 'bank-report.html', 'text/html', key=f'html_{turn_id}')
    elif status == 'clarification':
        st.warning(response['message'])
    else:
        st.error(response['message'])
    with st.expander('Трассировка'):
        st.json(trace)


def render_dictionary(gateway, user_id, dataset_id):
    catalog, card, profile = gateway.dataset_card(user_id, dataset_id, deadline=monotonic() + 5)
    with st.expander('Карточка набора'):
        st.text(catalog.label)
        st.text(f'Строк · {card.row_count} · Столбцов · {card.column_count}')
        if profile.get('sheet'):
            st.text(f"Лист · {profile['sheet']}")
            st.text(f"Пропусков · {profile['missing_count']} · Дубликатов · {profile['duplicate_count']}")
        st.dataframe([{'Поле': field.option.label, 'Тип': field.kind, 'Описание': field.option.description}
                      for field in catalog.fields], hide_index=True)
        st.dataframe([{'Метрика': metric.option.label, 'Единица': metric.unit, 'Описание': metric.option.description}
                      for metric in catalog.metrics], hide_index=True)
        section = st.radio('Редактировать', ['Поле', 'Метрику'], horizontal=True)
        entries = catalog.fields if section == 'Поле' else catalog.metrics
        choices = {entry.option.id: index for index, entry in enumerate(entries)}
        selected = st.selectbox('Запись словаря', choices, format_func=lambda item: entries[choices[item]].option.label)
        index = choices[selected]
        entry = entries[index]
        key = f'{dataset_id}_{catalog.ref.revision}_{section}_{selected}'
        with st.form(f'dictionary_{key}'):
            label = st.text_input('Название', entry.option.label, max_chars=160)
            description = st.text_area('Описание', entry.option.description, max_chars=400)
            option = replace(entry.option, label=label.strip(), description=description.strip())
            if section == 'Метрику':
                unit = st.text_input('Единица измерения', entry.unit, max_chars=50)
                aggregations = {'sum': 'Сумма', 'count_rows': 'Количество строк'}
                aggregation = st.selectbox('Формула', aggregations, index=list(aggregations).index(entry.aggregation),
                                           format_func=aggregations.__getitem__)
                numeric = {field.option.id: field.option.label for field in catalog.fields
                           if field.kind in ('integer', 'real')}
                field_index = list(numeric).index(entry.field_id) if entry.field_id in numeric else None
                field_id = st.selectbox('Числовое поле для суммы', numeric,
                                        index=field_index, format_func=numeric.__getitem__)
                edited_entry = replace(entry, option=option, unit=unit.strip(), aggregation=aggregation,
                                       field_id=field_id if aggregation == 'sum' else None)
            else:
                edited_entry = replace(entry, option=option)
            if st.form_submit_button('Сохранить словарь'):
                edited = (*entries[:index], edited_entry, *entries[index + 1:])
                catalog = replace(catalog, **({'fields': edited} if section == 'Поле' else {'metrics': edited}))
                try:
                    gateway.save_dictionary(user_id, catalog, deadline=monotonic() + 5)
                except PortError as error:
                    if error.code == 'dataset_changed':
                        st.error('Словарь изменился в другом сеансе. Обнови страницу.')
                    else:
                        st.error('Проверь название, единицы и числовое поле для формулы.')
                else:
                    st.session_state.dictionary_saved = True
                    st.rerun()
        if st.session_state.pop('dictionary_saved', False):
            st.success('Словарь сохранён.')


def render_chat(history, gateway, user_id):
    cards = history.list_chats(user_id, deadline=monotonic() + 5)
    chats = {card.conversation_id: card.title for card in cards}
    with st.sidebar:
        if st.button('Выйти из профиля'):
            st.session_state.clear()
            st.rerun()
        st.header('Диалоги')
        if st.button('Новый чат') or not chats:
            chat = history.create_chat(user_id, deadline=monotonic() + 5)
            st.session_state.chat_id = chat.conversation_id
            st.rerun()
        chat_id = st.selectbox('Активный чат', chats, format_func=chats.__getitem__, key='chat_id')
        state = history.load(user_id, chat_id, deadline=monotonic() + 5)
        dataset_key = f'dataset_{chat_id}'

        st.header('Наборы данных')
        schema = st.selectbox('Схема XLSX', ['Банковские балансы', 'Другая учебная таблица'])
        uploaded = st.file_uploader('Загрузить синтетический XLSX', type=['xlsx'])
        if st.button('Проверить и импортировать', disabled=uploaded is None):
            diagnostic = import_upload(gateway, user_id, uploaded, balances=schema == 'Банковские балансы')
            st.session_state.diagnostic = diagnostic
            if diagnostic['status'] == 'ok':
                st.session_state[dataset_key] = diagnostic['dataset_id']
        if 'diagnostic' in st.session_state:
            render_import(st.session_state.diagnostic)
        cards = gateway.list_datasets(user_id, deadline=monotonic() + 5)
        datasets = {card.ref.id: card.label for card in cards}
        if not datasets:
            st.info('Загрузи XLSX, чтобы начать анализ.')
            return
        default_dataset = state.dataset.id if state.dataset and state.dataset.id in datasets else next(iter(datasets))
        dataset_id = st.selectbox('Активный набор', datasets, format_func=datasets.__getitem__,
                                  index=list(datasets).index(default_dataset), key=dataset_key)
        render_dictionary(gateway, user_id, dataset_id)

    online = bool(os.getenv('DEEPSEEK_API_KEY', '').strip())
    model = DeepSeekAdapter() if online else LocalPlanner()
    st.caption('Режим DeepSeek.' if online else 'Учебный режим по правилам для балансов. Для DeepSeek задай DEEPSEEK_API_KEY.')
    st.caption('Пример · Сравни активы за 2026-01 и 2026-06')
    for turn in history.history(user_id, chat_id, deadline=monotonic() + 5):
        with st.chat_message('user'):
            st.text(turn.request.question)
        with st.chat_message('assistant'):
            render_response(asdict(turn.response))

    question = st.chat_input('Задайте вопрос о выбранном наборе', max_chars=4000)
    if question and question.strip():
        request = AgentRequest(chat_id, uuid4().hex, dataset_id, question.strip())
        with st.chat_message('user'):
            st.text(request.question)
        with st.chat_message('assistant'), st.spinner('Готовим ответ…'):
            result = BankDataAgent(model, gateway, history).ask(request, user_id=user_id)
            render_response(asdict(result))


def main():
    st.set_page_config(page_title='Bank Data Agent', layout='wide')
    root = Path(os.getenv('BANK_DATA_HOME') or '.bank-data').resolve()
    try:
        history, gateway = storage(root)
        if st.query_params.get('design') == 'vovan':
            from lobach_case.vovan_ui import render

            render(history, gateway, login=login, import_upload=import_upload,
                   render_import=render_import, render_dictionary=render_dictionary)
        else:
            st.title('Bank Data Agent')
            render_chat(history, gateway, login(history, gateway))
    except (PortError, OSError):
        st.error('Не удалось открыть локальное хранилище. Проверь доступность данных и обнови страницу.')


if __name__ == '__main__':
    main()
