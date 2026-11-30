"""Generate a local Superset bundle and a copy of the synthetic balance source."""

import argparse
import csv
import json
import sqlite3
from contextlib import closing
from http.client import HTTPConnection
from os import getenv
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
from urllib.parse import quote
from uuid import NAMESPACE_URL, uuid5
from zipfile import ZIP_DEFLATED, ZipFile

from lobach_case.data import seed_database


_VERSION = '1.0.0'
_TITLE = 'Балансы учебного банка'
_METRIC = 'balance_rub_m'
_CHARTS = (
    ('asset_comparison', 'Активы · январь и июнь', 'echarts_timeseries_bar'),
    ('asset_structure', 'Активы · валюты за июнь', 'pie'),
    ('asset_trend', 'Активы · по месяцам', 'echarts_timeseries_line'),
)
_SECRET_NAMES = ('BANK_BI_POSTGRES_PASSWORD', 'BANK_BI_READER_PASSWORD',
                 'SUPERSET_SECRET_KEY', 'SUPERSET_ADMIN_PASSWORD')


def _uuid(asset):
    return str(uuid5(NAMESPACE_URL, f'https://github.com/JbIXAqwe/lobach-case/bi/{asset}'))


def _source_csv(path: Path) -> None:
    with TemporaryDirectory() as directory:
        database = Path(directory) / 'source.sqlite3'
        seed_database(database)
        with closing(sqlite3.connect(database)) as db, path.open('w', newline='', encoding='utf-8') as file:
            rows = db.execute('SELECT period, metric, currency, amount_rub_m FROM balances ORDER BY 1, 2, 3')
            writer = csv.writer(file)
            writer.writerow(['period', 'metric', 'currency', 'amount_rub_m'])
            writer.writerows(rows)


def _dataset(name):
    return {
        'version': _VERSION, 'uuid': _uuid(name), 'database_uuid': _uuid('postgres'),
        'table_name': name, 'schema': 'bi',
        'columns': [
            {'column_name': 'label', 'verbose_name': 'Период или валюта', 'type': 'TEXT',
             'groupby': True, 'filterable': True, 'is_dttm': False},
            {'column_name': 'value', 'verbose_name': 'Активы, млн ₽', 'type': 'NUMERIC',
             'groupby': False, 'filterable': False, 'is_dttm': False},
        ],
        'metrics': [{'metric_name': _METRIC, 'verbose_name': 'Активы, млн ₽', 'expression': 'SUM(value)'}],
    }


def _chart(index, name, title, viz_type):
    params = {
        'datasource': f'{index}__table', 'slice_id': index, 'viz_type': viz_type,
        'adhoc_filters': [], 'time_range': 'No filter', 'row_limit': 100,
        'color_scheme': 'supersetColors', 'number_format': ',d',
    }
    if viz_type == 'pie':
        params.update(groupby=['label'], metric=_METRIC, donut=True, show_legend=True, sort_by_metric=True)
    else:
        params.update(x_axis='label', metrics=[_METRIC], groupby=[], show_legend=False,
                      y_axis_title='млн ₽', marker_enabled=True, x_axis_sort_asc=True)
    context = {
        'datasource': {'id': index, 'type': 'table'}, 'force': False,
        'queries': [{'columns': ['label'], 'metrics': [_METRIC], 'filters': [], 'time_range': 'No filter',
                     'orderby': [[_METRIC, False]] if viz_type == 'pie' else [['label', True]], 'row_limit': 100}],
        'form_data': params, 'result_type': 'full', 'result_format': 'json',
    }
    return {'version': _VERSION, 'uuid': _uuid(f'chart/{name}'), 'dataset_uuid': _uuid(name),
            'slice_name': title, 'viz_type': viz_type, 'params': params,
            'query_context': json.dumps(context, ensure_ascii=False)}


def _dashboard():
    parents = ['ROOT_ID', 'GRID_ID']
    position = {
        'DASHBOARD_VERSION_KEY': 'v2',
        'ROOT_ID': {'id': 'ROOT_ID', 'type': 'ROOT', 'children': ['GRID_ID']},
        'GRID_ID': {'id': 'GRID_ID', 'type': 'GRID', 'parents': ['ROOT_ID'], 'children': []},
        'HEADER_ID': {'id': 'HEADER_ID', 'type': 'HEADER', 'meta': {'text': _TITLE}},
    }
    for index, (name, title, _) in enumerate(_CHARTS, 1):
        row = 'ROW-trend' if name == 'asset_trend' else 'ROW-overview'
        chart = f'CHART-{name}'
        if row not in position:
            position['GRID_ID']['children'].append(row)
            position[row] = {'id': row, 'type': 'ROW', 'parents': parents, 'children': [],
                             'meta': {'background': 'BACKGROUND_TRANSPARENT'}}
        position[row]['children'].append(chart)
        position[chart] = {'id': chart, 'type': 'CHART', 'parents': [*parents, row], 'children': [],
                           'meta': {'chartId': index, 'uuid': _uuid(f'chart/{name}'), 'sliceName': title,
                                    'width': 12 if row == 'ROW-trend' else 6, 'height': 48}}
    return {'version': _VERSION, 'uuid': _uuid('dashboard'), 'slug': 'bank-data-agent',
            'dashboard_title': _TITLE, 'position': position, 'metadata': {'native_filter_configuration': []}}


def _bundle(path: Path, password: str) -> None:
    assets = {
        'metadata.yaml': {'version': _VERSION, 'type': 'Dashboard'},
        'databases/bank.yaml': {
            'version': _VERSION, 'uuid': _uuid('postgres'), 'database_name': 'Синтетические балансы',
            'sqlalchemy_uri': f'postgresql://bank_reader:{quote(password, safe="")}@source:5432/bank_demo',
            'allow_ctas': False, 'allow_cvas': False, 'allow_dml': False,
            'allow_file_upload': False, 'expose_in_sqllab': False, 'extra': {},
        },
        'dashboards/bank_data.yaml': _dashboard(),
    }
    for index, (name, title, viz_type) in enumerate(_CHARTS, 1):
        assets[f'datasets/bank/{name}.yaml'] = _dataset(name)
        assets[f'charts/{name}.yaml'] = _chart(index, name, title, viz_type)
    with ZipFile(path, 'w', compression=ZIP_DEFLATED) as bundle:
        for filename, content in assets.items():
            # JSON syntax is valid YAML and avoids an extra generator dependency.
            bundle.writestr(f'bank_dashboard/{filename}', json.dumps(content, ensure_ascii=False))


def _read_env(path: Path) -> dict[str, str]:
    return dict(line.split('=', 1) for line in path.read_text(encoding='utf-8').splitlines()
                if '=' in line and not line.lstrip().startswith('#'))


def _api(port, path, *, login=None, token=None):
    headers = {'Accept': 'application/json'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    body = None
    if login is not None:
        headers['Content-Type'] = 'application/json'
        body = json.dumps(login)
    with closing(HTTPConnection('127.0.0.1', port=port, timeout=15)) as connection:
        connection.request('POST' if login is not None else 'GET', path, body=body, headers=headers)
        with connection.getresponse() as response:
            if response.status != 200:
                raise RuntimeError(f'Superset {path} вернул HTTP {response.status}.')
            return json.load(response)


def verify(directory: Path) -> None:
    from generate_reports import demo_reports

    settings = _read_env(directory / '.env')
    port = int(getenv('BANK_BI_PORT', settings.get('BANK_BI_PORT', '8088')))
    login = {'username': 'bankadmin', 'password': settings['SUPERSET_ADMIN_PASSWORD'], 'provider': 'db'}
    token = _api(port, '/api/v1/security/login', login=login)['access_token']
    dashboard = _api(port, '/api/v1/dashboard/bank-data-agent', token=token)['result']
    layout = dashboard['position_json']
    nodes = json.loads(layout) if isinstance(layout, str) else layout
    chart_ids = {node['meta']['uuid']: node['meta']['chartId'] for node in nodes.values()
                 if isinstance(node, dict) and node.get('type') == 'CHART'}
    for scenario, report in demo_reports().items():
        chart_id = chart_ids[_uuid(f'chart/asset_{scenario}')]
        result = _api(port, f'/api/v1/chart/{chart_id}/data/?force=true', token=token)['result'][0]
        expected = {row['label']: row['value'] for row in report.report.rows}
        values = {row['label']: row[_METRIC] for row in result['data']}
        if values != expected or result.get('rowcount') != len(expected):
            raise RuntimeError(f'{scenario} · значения Superset отличаются от расчёта ядра.')
        print(f'{scenario} · совпали {len(expected)} строк, млн ₽')


def main(directory: Path = Path('.bank-bi')) -> None:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    env_file = directory / '.env'
    if not env_file.exists():
        with env_file.open('x', encoding='utf-8') as env:
            for name in _SECRET_NAMES:
                env.write(f'{name}={token_hex(24)}\n')
    secrets = _read_env(env_file)
    _source_csv(directory / 'balances.csv')
    _bundle(directory / 'bank-dashboard.zip', secrets['BANK_BI_READER_PASSWORD'])
    print(f'Подготовлены источник и дашборд Superset в {directory}.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Подготовить и проверить локальный BI-дашборд')
    parser.add_argument('--verify', action='store_true', help='Сверить данные Superset с расчётом ядра')
    args = parser.parse_args()
    verify(Path('.bank-bi')) if args.verify else main()
