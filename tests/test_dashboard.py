import csv
import json
from zipfile import ZipFile

from generate_dashboard import main
from generate_reports import demo_reports


def test_dashboard_bundle_has_three_registered_charts_and_the_demo_source(tmp_path):
    main(tmp_path)
    with (tmp_path / 'balances.csv').open(encoding='utf-8', newline='') as source:
        rows = list(csv.DictReader(source))
    assert len(rows) == 36
    june_assets = sum(int(row['amount_rub_m']) for row in rows
                      if row['metric'] == 'assets' and row['period'] == '2026-06')
    assert june_assets == demo_reports()['comparison'].report.rows[1]['value'] == 2750

    with ZipFile(tmp_path / 'bank-dashboard.zip') as bundle:
        assets = {name.removeprefix('bank_dashboard/'): json.loads(bundle.read(name)) for name in bundle.namelist()}
    dashboard = assets['dashboards/bank_data.yaml']
    chart_ids = {node['meta']['uuid'] for node in dashboard['position'].values()
                 if isinstance(node, dict) and node.get('type') == 'CHART'}
    charts = [asset for name, asset in assets.items() if name.startswith('charts/')]
    datasets = [asset for name, asset in assets.items() if name.startswith('datasets/')]
    assert chart_ids == {chart['uuid'] for chart in charts}
    assert {chart['dataset_uuid'] for chart in charts} == {dataset['uuid'] for dataset in datasets}
    assert len(charts) == len(datasets) == 3
    assert not assets['databases/bank.yaml']['allow_dml']
