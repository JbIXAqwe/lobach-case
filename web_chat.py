"""Run: streamlit run web_chat.py. Temporary CHAT-01 prototype."""
import streamlit as st

from lobach_case.chat_preview import PreviewChat

st.set_page_config(page_title='Bank Data Agent', layout='wide')
st.title('Bank Data Agent')
st.caption('Предварительный веб-чат: консольный агент по правилам, без LLM и постоянной истории.')
if 'preview' not in st.session_state:
    st.session_state.preview = PreviewChat()
preview = st.session_state.preview

with st.sidebar:
    st.header('Наборы данных')
    uploaded = st.file_uploader('Загрузить синтетический XLSX балансов', type=['xlsx'])
    if st.button('Проверить и импортировать', disabled=uploaded is None):
        st.session_state.diagnostic = preview.upload(uploaded.name, uploaded.getvalue())
        st.session_state.diagnostic_name = uploaded.name
        if st.session_state.diagnostic['status'] == 'ok':
            st.session_state.selected_dataset = st.session_state.diagnostic['dataset_id']
    if 'diagnostic' in st.session_state:
        diagnostic = st.session_state.diagnostic
        st.write(st.session_state.diagnostic_name)
        if diagnostic['status'] == 'ok':
            st.success('Импорт завершён.')
        else:
            st.error('Набор не импортирован.')
        st.write({label: diagnostic.get(key, 0) for label, key in [
            ('Строк', 'row_count'), ('Столбцов', 'column_count'),
            ('Пропусков', 'missing_count'), ('Дубликатов', 'duplicate_count')]})
        if diagnostic.get('columns'):
            st.dataframe([{k: column[k] for k in ('name', 'type', 'missing')}
                          for column in diagnostic['columns']])
        for issue in diagnostic.get('issues', []):
            st.write(issue['message'])
    selected = st.selectbox('Активный набор', list(preview.datasets),
                            format_func=preview.datasets.__getitem__, key='selected_dataset')
    st.caption('Наборы и диалоги временные, только в текущей сессии браузера.')


def render_result(result):
    status = result['status']
    if status == 'ok':
        report = result['report']
        st.write(f"{report['metric']} · {report['unit']}")
        st.dataframe(report['rows'])
    elif status == 'clarification':
        st.warning(result['message'])
    else:
        st.error(result.get('message', 'Запрос не выполнен.'))
    with st.expander('Трассировка'):
        st.json(result.get('trace', {}))


st.caption('Пример: Сравни активы за 2026-01 и 2026-06')
for role, message in preview.messages[selected]:
    with st.chat_message(role):
        if role == 'user':
            st.text(message)
        else:
            render_result(message)
if question := st.chat_input('Задайте вопрос о выбранном наборе'):
    if question.strip():
        with st.chat_message('user'):
            st.text(question)
        with st.chat_message('assistant'):
            render_result(preview.ask(selected, question))
