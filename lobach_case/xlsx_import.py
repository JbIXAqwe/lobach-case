"""DATA-01: inspect an XLSX worksheet and import valid rows into a new SQLite file."""
from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.styles.numbers import is_datetime
from openpyxl.utils.exceptions import InvalidFileException
from xml.etree.ElementTree import ParseError

MAX_ROWS = 10_000
MAX_COLUMNS = 100
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_UNPACKED_BYTES = 100 * 1024 * 1024
BALANCE_FIELDS = ('period', 'metric', 'currency', 'amount_rub_m')
_MONTH = re.compile(r'[1-9][0-9]{3}-(0[1-9]|1[0-2])')


def _kind(value):
    if value is None or isinstance(value, str) and not value.strip():
        return 'missing'
    if isinstance(value, bool):
        return 'boolean'
    if isinstance(value, int):
        return 'integer'
    if isinstance(value, float):
        return 'number' if math.isfinite(value) else 'invalid'
    if isinstance(value, datetime):
        return 'datetime'
    if isinstance(value, date):
        return 'date'
    if isinstance(value, str):
        return 'text'
    return 'invalid'


def _identifier(name):
    return '"' + name.replace('"', '""') + '"'


def _calendar_kind(values):
    if values and all(_MONTH.fullmatch(value) for value in values):
        return 'month'
    try:
        if values and all(date.fromisoformat(value).isoformat() == value for value in values):
            return 'date'
    except ValueError:
        pass
    return None


def inspect_xlsx(source: Path, *, sheet: str | None = None, balances: bool = False) -> dict:
    """Return a JSON-friendly diagnostic and validated rows; never modify source."""
    source = Path(source)
    report = {'status': 'error', 'sheet': None, 'row_count': 0, 'column_count': 0,
              'columns': [], 'missing_count': 0, 'duplicate_count': 0,
              'duplicate_key_count': 0, 'issues': [], 'rows': []}
    issues = report['issues']

    def issue(code, message, **details):
        issues.append({'code': code, 'message': message, **details})

    try:
        if source.suffix.lower() != '.xlsx':
            raise ValueError('Поддерживается только XLSX.')
        if source.stat().st_size > MAX_FILE_BYTES:
            raise ValueError('Файл превышает лимит 20 МБ.')
        with ZipFile(source) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED_BYTES:
                raise ValueError('Распакованный XLSX превышает лимит 100 МБ.')
        workbook = load_workbook(source, read_only=True, data_only=False, keep_links=False)
        try:
            if sheet is not None and sheet not in workbook.sheetnames:
                raise ValueError(f'Лист не найден: {sheet}')
            worksheet = workbook[sheet] if sheet is not None else workbook.worksheets[0]
            report['sheet'] = worksheet.title
            if (worksheet.max_column or 0) > MAX_COLUMNS or (worksheet.max_row or 0) > MAX_ROWS + 1:
                raise ValueError('Превышен лимит строк или столбцов.')
            raw = []
            for index, cells in enumerate(worksheet.iter_rows(), 1):
                if index > MAX_ROWS + 1 or len(cells) > MAX_COLUMNS:
                    raise ValueError('Превышен лимит строк или столбцов.')
                values = []
                for column, cell in enumerate(cells, 1):
                    if cell.data_type in ('f', 'e'):
                        issue('unsupported_cell', 'Формулы и ошибки Excel не поддерживаются.', row=index, column=column)
                    value = cell.value
                    if isinstance(value, datetime) and value.time() == time.min and is_datetime(cell.number_format) == 'date':
                        value = value.date()
                    values.append(value)
                raw.append(tuple(values))
        finally:
            workbook.close()
    except (OSError, ValueError, BadZipFile, InvalidFileException, ParseError, KeyError, IndexError, TypeError) as error:
        issue('invalid_file', f'Не удалось прочитать XLSX: {error}')
        return report

    if not raw:
        issue('empty_sheet', 'Лист пуст.')
        return report
    width = max((i + 1 for row in raw for i, value in enumerate(row) if _kind(value) != 'missing'), default=0)
    headers = [str(value).strip() if isinstance(value, str) else '' for value in raw[0][:width]]
    headers += [''] * (width - len(headers))
    report['column_count'] = width
    if not headers or any(not header or '\x00' in header for header in headers):
        issue('invalid_headers', 'Заголовки должны быть непустыми текстовыми именами.')
    if len({header.casefold() for header in headers}) != len(headers):
        issue('duplicate_headers', 'Названия столбцов повторяются.')
    if balances and set(headers) != set(BALANCE_FIELDS):
        issue('invalid_schema', 'Для balances ожидаются period, metric, currency, amount_rub_m.')
    rows = [(index, (row + (None,) * width)[:width]) for index, row in enumerate(raw[1:], 2)]
    while rows and all(_kind(value) == 'missing' for value in rows[-1][1]):
        rows.pop()
    report['row_count'] = len(rows)
    if not rows:
        issue('empty_data', 'Нет строк данных.')
    for column, name in enumerate(headers):
        counts = Counter(_kind(row[column]) for _, row in rows)
        missing = counts.pop('missing', 0)
        report['missing_count'] += missing
        kinds = set(counts)
        if kinds <= {'integer', 'number'} and kinds:
            inferred = 'number' if 'number' in kinds else 'integer'
        elif len(kinds) == 1:
            inferred = next(iter(kinds))
        else:
            inferred = 'mixed' if kinds else 'unknown'
        profile = {'name': name, 'type': inferred, 'types': dict(counts), 'missing': missing}
        if inferred == 'text' and not missing:
            calendar_kind = _calendar_kind([row[column] for _, row in rows])
            if calendar_kind:
                profile['calendar_kind'] = calendar_kind
        report['columns'].append(profile)
        if missing:
            issue('missing_values', f'Пропуски в столбце {name}: {missing}.', column=name, count=missing)
        if inferred in ('mixed', 'invalid') or 'invalid' in kinds:
            issue('invalid_type', f'Несовместимые или неподдерживаемые типы в столбце {name}.', column=name)
    seen = set()
    for index, row in rows:
        key = tuple((_kind(value), value if _kind(value) != 'missing' else None) for value in row)
        if key in seen:
            report['duplicate_count'] += 1
            issue('duplicate_row', 'Повторяющаяся строка.', row=index)
        seen.add(key)
    if balances and len(headers) == 4 and set(headers) == set(BALANCE_FIELDS):
        keys = set()
        months = {}
        for index, row in rows:
            record = dict(zip(headers, row))
            period, metric, currency, amount = (record[field] for field in BALANCE_FIELDS)
            valid_period = isinstance(period, str) and _MONTH.fullmatch(period)
            valid_metric = metric in ('assets', 'liabilities')
            valid_currency = currency in ('RUB', 'USD', 'EUR')
            if not (valid_period and valid_metric and valid_currency and type(amount) is int and 0 <= amount <= 2**63 - 1):
                issue('invalid_balance', 'Некорректный период, метрика, валюта или целая неотрицательная сумма.', row=index)
            key = (period, metric, currency)
            if key in keys:
                report['duplicate_key_count'] += 1
                issue('duplicate_key', 'Повтор ключа period/metric/currency.', row=index)
            keys.add(key)
            if valid_period and valid_metric and valid_currency:
                months.setdefault(period, set()).add((metric, currency))
        for period, positions in months.items():
            if len(positions) != 6:
                issue('incomplete_period', f'Неполный срез за {period}: {len(positions)} из 6 позиций.')
    if not issues:
        report['status'] = 'ok'
        report['rows'] = [dict(zip(headers, row)) for _, row in rows]
    return report


def import_xlsx(source: Path, destination: Path, *, sheet: str | None = None, balances: bool = False) -> dict:
    """Import only a clean report into a new DB; never overwrite existing files."""
    report = inspect_xlsx(source, sheet=sheet, balances=balances)
    rows = report.pop('rows')
    if report['status'] != 'ok':
        return report
    destination = Path(destination)
    created = False
    try:
        destination.touch(exist_ok=False)
        created = True
        with closing(sqlite3.connect(destination)) as connection, connection:
            if balances:
                connection.execute("""CREATE TABLE balances (
                    period TEXT NOT NULL,
                    metric TEXT NOT NULL CHECK (metric IN ('assets', 'liabilities')),
                    currency TEXT NOT NULL CHECK (currency IN ('RUB', 'USD', 'EUR')),
                    amount_rub_m INTEGER NOT NULL CHECK (typeof(amount_rub_m) = 'integer' AND amount_rub_m >= 0),
                    PRIMARY KEY (period, metric, currency)
                ) WITHOUT ROWID""")
                connection.executemany('INSERT INTO balances VALUES (?, ?, ?, ?)',
                                       [tuple(row[field] for field in BALANCE_FIELDS) for row in rows])
            else:
                types = {'integer': 'INTEGER', 'number': 'REAL', 'boolean': 'INTEGER',
                         'text': 'TEXT', 'date': 'TEXT', 'datetime': 'TEXT'}
                names = [column['name'] for column in report['columns']]
                definitions = ', '.join(f'{_identifier(c["name"])} {types[c["type"]]}' for c in report['columns'])
                connection.execute(f'CREATE TABLE imported_data ({definitions})')
                placeholders = ', '.join('?' for _ in names)
                connection.executemany(f'INSERT INTO imported_data VALUES ({placeholders})',
                    [tuple(value.isoformat() if isinstance(value, (date, datetime)) else value
                           for value in (row[name] for name in names)) for row in rows])
        report['database'] = str(destination)
        report['table'] = 'balances' if balances else 'imported_data'
    except (OSError, sqlite3.Error, OverflowError) as error:
        if created:
            destination.unlink(missing_ok=True)
        report['status'] = 'error'
        report['issues'].append({'code': 'database_error', 'message': f'Не удалось сохранить данные: {error}'})
    return report


def main():
    parser = argparse.ArgumentParser(description='DATA-01: диагностика и импорт XLSX')
    parser.add_argument('source', type=Path)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--sheet')
    parser.add_argument('--balances', action='store_true', help='Проверить схему банковских балансов')
    args = parser.parse_args()
    result = import_xlsx(args.source, args.db, sheet=args.sheet, balances=args.balances)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['status'] == 'ok' else 1


if __name__ == '__main__':
    raise SystemExit(main())
