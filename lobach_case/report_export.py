"""Export a successful agent response as CSV, XLSX or PDF."""

import argparse
import csv
import json
import math
import os
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from functools import lru_cache
from html import escape
from io import BytesIO, StringIO
from pathlib import Path
from typing import Literal

from agent.contracts import Period, ReportResponse, Scalar
from agent.sql import missing_month_ranges

ExportFormat = Literal['csv', 'xlsx', 'pdf']
FORMATS = ('csv', 'xlsx', 'pdf')


@dataclass(frozen=True, slots=True)
class _ExportData:
    metadata: tuple[tuple[str, Scalar], ...]
    headers: tuple[str, ...]
    rows: tuple[tuple[Scalar, ...], ...]
    chart_columns: tuple[int, int] | None
    chart_title: str
    trend: bool


def format_period(item: dict) -> str:
    period = Period(item['start'], item['end_exclusive'])
    last = (date.fromisoformat(period.end_exclusive) - timedelta(days=1)).isoformat()
    return period.start if period.start == last else f'{period.start} — {last}'


def trend_gap_ranges(report: dict) -> tuple[tuple[str, str], ...]:
    """Find months between observations that have no calculated value."""
    if report.get('scenario') != 'trend':
        return ()
    return report.get('missing_month_ranges') or missing_month_ranges(row['label'] for row in report['rows'])


def trend_gap_message(report: dict) -> str:
    ranges = trend_gap_ranges(report)
    if not ranges:
        return ''
    labels = (first if first == last else f'{first} — {last}' for first, last in ranges)
    return 'В ряду есть месяцы без данных — ' + ', '.join(labels) + '.'


def _export_data(response: ReportResponse | dict) -> _ExportData:
    payload = asdict(response) if isinstance(response, ReportResponse) else response
    if not isinstance(payload, dict) or payload.get('status') != 'ok':
        raise ValueError('Экспорт доступен для успешно рассчитанного отчёта.')
    try:
        report = payload['report']
        trace = payload['trace']
        plan = trace['plan']
        columns = report['columns']
        keys = tuple(column['key'] for column in columns)
        column_keys = set(keys)
        headers = tuple(column['label'] for column in columns)
        records = report['rows']
        if any(row.keys() != column_keys for row in records):
            raise ValueError('Строка не совпадает с колонками отчёта.')
        rows = tuple(tuple(row[key] for key in keys) for row in records)
        periods = tuple(format_period(period) for period in plan['periods'])
        if not periods and report.get('scenario') == 'structure' and plan.get('time_field_id') is None:
            periods = ('Весь доступный набор',)
        metadata = [('Метрика', report['metric']), ('Единицы', report['unit'])]
        if trace.get('source'):
            metadata.append(('Источник', trace['source']))
        metadata.extend(('Период', label) for label in periods)
        if gap_message := trend_gap_message(report):
            metadata.append(('Полнота ряда', gap_message))
        filters = plan['filters']
        if filters:
            metadata.extend((f"Фильтр · {item['field_id']}", item['value']) for item in filters)
        else:
            metadata.append(('Фильтры', 'Без фильтров'))
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ValueError('Ответ агента не содержит полного отчёта и применённого плана.') from None
    if not keys or len(column_keys) != len(keys) or not rows or not periods:
        raise ValueError('Для экспорта нужны колонки, строки и период отчёта.')
    for row in (*metadata, headers, *rows):
        for value in row:
            if type(value) not in (str, int, float, bool, type(None)) or (
                type(value) is float and not math.isfinite(value)
            ):
                raise ValueError('Отчёт содержит значение, которое нельзя экспортировать.')
    chart_columns = None
    if {'label', 'value'} <= column_keys:
        value_index = keys.index('value')
        if all(type(row[value_index]) in (int, float) for row in rows):
            chart_columns = keys.index('label'), value_index
    return _ExportData(tuple(metadata), headers, rows, chart_columns,
                       f"{report['metric']}, {report['unit']}", report.get('scenario') == 'trend')


def _csv_value(value: Scalar) -> Scalar:
    formula_prefixes = ('=', '+', '-', '@', '＝', '＋', '－', '＠')
    if isinstance(value, str) and value.lstrip(' \t\r\n\ufeff').startswith(formula_prefixes):
        return "'" + value
    return value


def _render_csv(data: _ExportData) -> bytes:
    buffer = StringIO(newline='')
    writer = csv.writer(buffer)
    for row in (*data.metadata, (), data.headers, *data.rows):
        writer.writerow(_csv_value(value) for value in row)
    return buffer.getvalue().encode('utf-8-sig')


def _render_xlsx(data: _ExportData) -> bytes:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, LineChart, Reference
    from openpyxl.chart.data_source import AxDataSource, NumData, NumVal, StrData, StrRef, StrVal
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    report = workbook.active
    report.title = 'Отчёт'
    details = workbook.create_sheet('Параметры')
    for sheet, headers, rows in (
        (report, data.headers, data.rows),
        (details, ('Параметр', 'Значение'), data.metadata),
    ):
        for values in (headers, *rows):
            sheet.append(values)
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value, str):
                    cell.data_type = 's'
                    cell.alignment = Alignment(wrap_text=True, vertical='top')
        for cell in sheet[1]:
            cell.fill = PatternFill('solid', fgColor='17372F')
            cell.font = Font(color='FFFFFF', bold=True)
        for column in sheet.columns:
            column_width = max(len(str(cell.value or '')) for cell in column) + 4
            sheet.column_dimensions[column[0].column_letter].width = max(14, min(54, column_width))
        sheet.freeze_panes = 'A2'
    report.auto_filter.ref = report.dimensions
    if data.chart_columns is not None:
        labels, values = (index + 1 for index in data.chart_columns)
        chart = LineChart() if data.trend else BarChart()
        chart.title = data.chart_title
        chart.style = 10
        chart.legend = None
        chart.width, chart.height = 22, 10
        chart.add_data(Reference(report, min_col=values, min_row=1, max_row=report.max_row),
                       titles_from_data=True)
        points = [StrVal(idx=index, v=str(row[labels - 1])) for index, row in enumerate(data.rows)]
        categories = Reference(report, min_col=labels, min_row=2, max_row=report.max_row)
        series = chart.series[0]
        series.cat = AxDataSource(strRef=StrRef(f=str(categories),
                                               strCache=StrData(ptCount=len(points), pt=points)))
        series.val.numRef.numCache = NumData(ptCount=len(data.rows), pt=[
            NumVal(idx=index, v=row[values - 1]) for index, row in enumerate(data.rows)
        ])
        if data.trend:
            series.marker.symbol = 'circle'
            series.graphicalProperties.line.solidFill = '247654'
        else:
            series.graphicalProperties.solidFill = '247654'
            amounts = [row[values - 1] for row in data.rows]
            if min(amounts) >= 0:
                chart.y_axis.scaling.min = 0
            elif max(amounts) <= 0:
                chart.y_axis.scaling.max = 0
        report.add_chart(chart, f'{get_column_letter(len(data.headers) + 2)}2')
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _pdf_font_path() -> Path:
    configured = os.getenv('BANK_DATA_PDF_FONT')
    candidates = (Path(configured).expanduser(),) if configured else (
        Path(os.getenv('WINDIR', 'C:/Windows')) / 'Fonts' / 'arial.ttf',
        Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
        Path('/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf'),
        Path('/System/Library/Fonts/Supplemental/Arial.ttf'),
    )
    for path in candidates:
        if path.is_file():
            return path.resolve()
    raise ValueError('Укажите путь к TTF-шрифту с кириллицей в BANK_DATA_PDF_FONT.')


@lru_cache(maxsize=4)
def _register_pdf_font(path: Path) -> str:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    name = f'LobachExport-{abs(hash(path))}'
    pdfmetrics.registerFont(TTFont(name, str(path)))
    return name


def _pdf_chart(data: _ExportData, width: float, font: str):
    from reportlab.graphics.charts.barcharts import VerticalBarChart
    from reportlab.graphics.charts.linecharts import HorizontalLineChart
    from reportlab.graphics.shapes import Drawing
    from reportlab.graphics.widgets.markers import makeMarker
    from reportlab.lib import colors

    label_column, value_column = data.chart_columns
    labels = [str(row[label_column]) for row in data.rows]
    values = [row[value_column] for row in data.rows]
    chart = HorizontalLineChart() if data.trend else VerticalBarChart()
    green = colors.HexColor('#247654')
    chart.x, chart.y, chart.width, chart.height = 66, 28, width - 82, 130
    chart.data = [values]
    chart.categoryAxis.labels.fontName = font
    chart.categoryAxis.labels.fontSize = 8
    chart.categoryAxis.labels.dy = -4
    chart.valueAxis.labels.fontName = font
    chart.valueAxis.labels.fontSize = 8
    chart.valueAxis.visibleGrid = True
    chart.valueAxis.gridStrokeColor = colors.HexColor('#DCE5DE')
    tick_stride = max(1, math.ceil(len(labels) / 8))
    chart.categoryAxis.categoryNames = [
        (label if len(label) <= 14 else label[:13] + '…') if index % tick_stride == 0 else ''
        for index, label in enumerate(labels)
    ]
    if data.trend:
        chart.lines[0].strokeColor = green
        chart.lines[0].strokeWidth = 2
        if len(values) <= 30:
            chart.lines[0].symbol = makeMarker('Circle', size=4, fillColor=green)
    else:
        chart.bars[0].fillColor = green
        chart.bars[0].strokeColor = green
        chart.valueAxis.valueMin = min(0, min(values))
        chart.valueAxis.valueMax = max(0, max(values)) if any(values) else 1
    drawing = Drawing(width, 170)
    drawing.add(chart)
    return drawing


def _render_pdf(data: _ExportData) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

    font = _register_pdf_font(_pdf_font_path())
    paper = landscape(A4) if len(data.headers) > 4 else A4
    buffer = BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=paper, leftMargin=40, rightMargin=40,
                                 topMargin=40, bottomMargin=40, title='Bank Data Agent')
    body = ParagraphStyle('Report body', fontName=font, fontSize=10, leading=14,
                          textColor=colors.HexColor('#172D27'))
    heading = ParagraphStyle('Report heading', parent=body, fontSize=23, leading=28)
    white = ParagraphStyle('Report columns', parent=body, textColor=colors.white)

    def paragraph(value: Scalar, style=body):
        text = '' if value is None else str(value)
        return Paragraph(escape(text).replace('\n', '<br/>'), style)

    rows = [[paragraph(value, white) for value in data.headers]]
    rows.extend([paragraph(value) for value in row] for row in data.rows)
    table = LongTable(rows, colWidths=[document.width / len(data.headers)] * len(data.headers),
                      repeatRows=1, splitInRow=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#17372F')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.HexColor('#F1F6F3'), colors.white]),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    elements = [
        paragraph('Bank Data Agent', body), Spacer(1, 9),
        paragraph('Аналитический отчёт', heading), Spacer(1, 14),
        *(paragraph(f'{label} · {value}') for label, value in data.metadata),
        Spacer(1, 16),
    ]
    if data.chart_columns is not None:
        elements.extend([paragraph(f'График · {data.chart_title}'),
                         _pdf_chart(data, document.width, font), Spacer(1, 8)])
    document.build([*elements, table])
    return buffer.getvalue()


def export_report(response: ReportResponse | dict, file_format: ExportFormat) -> bytes:
    """Return the selected document using only calculated rows and applied filters."""
    renderers = {'csv': _render_csv, 'xlsx': _render_xlsx, 'pdf': _render_pdf}
    renderer = renderers.get(file_format)
    if renderer is None:
        raise ValueError('Поддерживаемые форматы экспорта: CSV, XLSX и PDF.')
    try:
        return renderer(_export_data(response))
    except ModuleNotFoundError as error:
        if error.name in ('openpyxl', 'reportlab'):
            raise ValueError('Для XLSX и PDF установите зависимости из requirements-export.txt.') from None
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description='Выгрузка рассчитанного ответа агента в CSV, XLSX или PDF')
    parser.add_argument('source', type=Path, help='Файл JSON с ответом агента')
    parser.add_argument('destination', type=Path, help='Новый файл CSV, XLSX или PDF')
    arguments = parser.parse_args()
    try:
        payload = json.loads(arguments.source.read_text(encoding='utf-8-sig'))
        contents = export_report(payload, arguments.destination.suffix.lower().lstrip('.'))
        output = arguments.destination.open('xb')
        try:
            with output:
                output.write(contents)
        except OSError:
            arguments.destination.unlink(missing_ok=True)
            raise
    except (OSError, ValueError) as error:
        parser.exit(1, f'Экспорт не выполнен. {error}\n')
    print(f'Отчёт сохранён в {arguments.destination}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
