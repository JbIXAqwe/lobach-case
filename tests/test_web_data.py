from dataclasses import replace
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from sqlite3 import DatabaseError
from time import monotonic
from uuid import uuid4

import pytest
from openpyxl import Workbook

from agent.contracts import AnalysisPlan, Period, PortError
from agent.sql import execute_report, prepare_report
from lobach_case.conversation_store import SQLiteConversationStore
from lobach_case.dataset_catalog import SQLiteDataGateway


def _xlsx(*rows):
    workbook = Workbook()
    for row in rows:
        workbook.active.append(row)
    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


def test_generic_workbook_catalog_survives_restart_and_supports_a_new_schema(tmp_path):
    root = tmp_path / 'data'
    gateway = SQLiteDataGateway(root)
    owner, stranger = uuid4().hex, uuid4().hex
    file = _xlsx(('Дата', 'Сумма'), (date(2026, 1, 10), 10), (date(2026, 2, 10), 20))
    source = tmp_path / 'Синтетические платежи.xlsx'
    source.write_bytes(file)
    limits = {'deadline': monotonic() + 15}
    upload = gateway.import_dataset(owner, source, balances=False, **limits)
    assert upload['status'] == 'ok'
    dataset_id = upload['dataset_id']
    assert 'database' not in upload
    gateway = SQLiteDataGateway(root)
    catalog, card, profile = gateway.dataset_card(owner, dataset_id, **limits)
    assert card.row_count == profile['row_count'] == 2 and catalog.fields[0].kind == 'date'
    assert gateway.list_datasets(owner, **limits) == (card,)
    assert gateway.list_datasets(stranger, **limits) == ()
    with pytest.raises(PortError, match='not_found'):
        gateway.get_catalog(stranger, dataset_id, deadline=monotonic() + 5)
    with pytest.raises(PortError, match='not_found'):
        with gateway.open_reader(stranger, catalog.ref, deadline=monotonic() + 5):
            pytest.fail('An unauthorized reader opened the dataset')

    metric = replace(catalog.metrics[1], unit='₽', option=replace(catalog.metrics[1].option, description='Платежи'))
    edited = replace(catalog, metrics=(catalog.metrics[0], metric))
    gateway.save_dictionary(owner, edited, **limits)
    with pytest.raises(PortError, match='dataset_changed'):
        gateway.save_dictionary(owner, edited, **limits)
    with pytest.raises(PortError, match='dataset_changed'):
        with gateway.open_reader(owner, catalog.ref, deadline=monotonic() + 5):
            pytest.fail('An obsolete catalog revision opened the dataset')
    catalog = SQLiteDataGateway(root).get_catalog(owner, dataset_id, **limits)
    assert catalog.metrics[1] == metric
    forged = replace(catalog, table='sqlite_schema')
    with pytest.raises(PortError, match='invalid_data'):
        gateway.save_dictionary(owner, forged, **limits)

    prepared = prepare_report(catalog, AnalysisPlan(
        scenario='trend', metric_id=metric.option.id, periods=(Period('2026-01-01', '2026-03-01'),),
    ))
    deadline = monotonic() + 5
    with gateway.open_reader(owner, catalog.ref, deadline=deadline) as reader:
        report = execute_report(reader, prepared, deadline=deadline)
        assert report.unit == '₽'
        assert report.rows == ({'label': '2026-01', 'value': 10}, {'label': '2026-02', 'value': 20})
        with pytest.raises(DatabaseError):
            reader.execute('CREATE TABLE should_fail (id INT)')


def test_broken_workbooks_do_not_publish_a_dataset(tmp_path):
    gateway = SQLiteDataGateway(tmp_path / 'data')
    owner = uuid4().hex
    content = _xlsx(('Месяц', 'Сумма'), ('2026-01', 10), ('2026-01', 10), ('2026-02', None))
    source = tmp_path / 'broken.xlsx'
    source.write_bytes(content)
    deadline = monotonic() + 5
    upload = gateway.import_dataset(owner, source, balances=False, deadline=deadline)
    assert upload['status'] == 'error'
    assert upload['duplicate_count'] == upload['missing_count'] == 1
    assert gateway.list_datasets(owner, deadline=deadline) == ()

def test_imported_timestamps_and_structure_without_a_calendar_can_be_queried(tmp_path):
    gateway = SQLiteDataGateway(tmp_path / 'data')
    owner = uuid4().hex
    deadline = monotonic() + 10
    timestamp_file = tmp_path / 'timestamps.xlsx'
    timestamp_file.write_bytes(_xlsx(('Время', 'Сумма'),
                                     (datetime(2026, 1, 5, 9), 10),
                                     (datetime(2026, 2, 1, 12), 20)))
    timestamps = gateway.import_dataset(owner, timestamp_file, balances=False, deadline=deadline)
    catalog = gateway.get_catalog(owner, timestamps['dataset_id'], deadline=deadline)
    assert catalog.fields[0].kind == 'datetime'
    prepared = prepare_report(catalog, AnalysisPlan(
        scenario='trend', metric_id='sum_field_2', periods=(Period('2026-01-01', '2026-03-01'),),
    ))
    with gateway.open_reader(owner, catalog.ref, deadline=deadline) as reader:
        assert execute_report(reader, prepared, deadline=deadline).rows == (
            {'label': '2026-01', 'value': 10}, {'label': '2026-02', 'value': 20},
        )

    department_file = tmp_path / 'departments.xlsx'
    department_file.write_bytes(_xlsx(('Отдел', 'Сумма'), ('Север', 10), ('Юг', 20), ('Север', 30)))
    departments = gateway.import_dataset(owner, department_file, balances=False, deadline=deadline)
    catalog = gateway.get_catalog(owner, departments['dataset_id'], deadline=deadline)
    prepared = prepare_report(catalog, AnalysisPlan(
        scenario='structure', metric_id='row_count', dimension_id='field_1',
    ))
    assert prepared.plan.time_field_id is None and prepared.plan.periods == ()
    with gateway.open_reader(owner, catalog.ref, deadline=deadline) as reader:
        assert execute_report(reader, prepared, deadline=deadline).rows == (
            {'label': 'Север', 'value': 2}, {'label': 'Юг', 'value': 1},
        )


def test_web_upload_and_dictionary_editor(tmp_path, monkeypatch):
    AppTest = pytest.importorskip('streamlit.testing.v1').AppTest
    monkeypatch.setenv('BANK_DATA_HOME', str(tmp_path))
    user_id, key = SQLiteConversationStore(tmp_path / 'chat.sqlite3').create_profile(deadline=monotonic() + 5)
    gateway = SQLiteDataGateway(tmp_path / 'data')
    demo = gateway.create_demo(user_id, deadline=monotonic() + 5)
    script = Path(__file__).resolve().parents[1] / 'web_chat.py'
    app = AppTest.from_file(str(script)).run()
    app.text_input[0].set_value(key)
    app.button[0].click().run()

    def element(widgets, label):
        return next(widget for widget in widgets if widget.label == label)

    schema = element(app.selectbox, 'Схема XLSX')
    schema.set_value('Другая учебная таблица').run()
    uploader = app.get('file_uploader')[0]
    if not hasattr(uploader, 'set_value'):
        pytest.skip('This Streamlit version does not simulate file uploads')
    content = _xlsx(('Месяц', 'Сумма'), ('2026-01', 10), ('2026-02', 20))
    uploader.set_value(('Учебные платежи.xlsx', content,
                        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')).run()
    element(app.button, 'Проверить и импортировать').click().run()
    assert not app.exception and not app.error
    dataset_id = element(app.selectbox, 'Активный набор').value
    assert dataset_id != demo.id
    element(app.text_input, 'Название').set_value('Период платежа')
    element(app.button, 'Сохранить словарь').click().run()
    assert not app.exception and not app.error
    catalog = gateway.get_catalog(user_id, dataset_id, deadline=monotonic() + 5)
    assert catalog.fields[0].option.label == 'Период платежа'
    assert catalog.fields[0].kind == 'month'
