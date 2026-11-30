import csv
import json
import unittest
from dataclasses import asdict, replace
from importlib.util import find_spec
from io import BytesIO, StringIO

from agent.contracts import (
    AgentTrace, AnalysisPlan, AppliedPlan, Filter, Period, Report, ReportColumn, ReportResponse,
)
from agent.demo import DEMO_CATALOG
from lobach_case.report_export import export_report


def calculated_response():
    plan = AppliedPlan.from_analysis(AnalysisPlan(
        scenario='trend', metric_id='assets', time_field_id='period',
        periods=(Period('2026-01-01', '2026-03-01'),), filters=(Filter('currency', 'RUB'),),
    ), DEMO_CATALOG.metrics[0])
    return ReportResponse(
        Report('trend', 'Активы', 'млн ₽',
               (ReportColumn('label', 'Период', 'month'), ReportColumn('value', 'Активы', 'integer')),
               ({'label': '2026-01', 'value': 1200}, {'label': '2026-02', 'value': 1300})),
        AgentTrace(turn_id='test', elapsed_ms=1, dataset=DEMO_CATALOG.ref, source=DEMO_CATALOG.label, plan=plan),
    )


class ReportExportTests(unittest.TestCase):
    def test_csv_exports_json_response_rows_and_effective_filters(self):
        payload = json.loads(json.dumps(asdict(calculated_response())))
        data = export_report(payload, 'csv')
        self.assertTrue(data.startswith(b'\xef\xbb\xbf'))
        rows = list(csv.reader(StringIO(data.decode('utf-8-sig'))))
        self.assertIn(['Единицы', 'млн ₽'], rows)
        self.assertIn(['Период', '2026-01-01 — 2026-02-28'], rows)
        self.assertIn(['Фильтр · metric', 'assets'], rows)
        self.assertIn(['Фильтр · currency', 'RUB'], rows)
        self.assertEqual(rows[-3:], [['Период', 'Активы'], ['2026-01', '1200'], ['2026-02', '1300']])

    def test_csv_preserves_negative_numbers_and_marks_formula_like_text(self):
        response = calculated_response()
        report = replace(response.report, rows=({'label': '=1+1', 'value': -42},))
        output = export_report(replace(response, report=report), 'csv').decode('utf-8-sig')
        self.assertEqual(list(csv.reader(StringIO(output)))[-1], ["'=1+1", '-42'])

    def test_export_labels_an_internal_gap_without_inventing_a_missing_row(self):
        response = calculated_response()
        report = replace(response.report, rows=(
            response.report.rows[0], {'label': '2026-04', 'value': 1400},
        ))
        output = export_report(replace(response, report=report), 'csv').decode('utf-8-sig')
        rows = list(csv.reader(StringIO(output)))
        self.assertIn(['Полнота ряда', 'В ряду есть месяцы без данных — 2026-02 — 2026-03.'], rows)
        self.assertEqual(rows[-2:], [['2026-01', '1200'], ['2026-04', '1400']])

    @unittest.skipUnless(find_spec('openpyxl'), 'install requirements-export.txt for XLSX verification')
    def test_xlsx_preserves_numbers_and_stores_formula_like_labels_as_text(self):
        from openpyxl import load_workbook

        response = calculated_response()
        report = replace(response.report, rows=({'label': '=1+1', 'value': 1200}, response.report.rows[1]))
        workbook = load_workbook(BytesIO(export_report(replace(response, report=report), 'xlsx')))
        try:
            self.assertEqual(workbook.sheetnames, ['Отчёт', 'Параметры'])
            sheet = workbook['Отчёт']
            self.assertEqual(sheet['A2'].value, '=1+1')
            self.assertEqual(sheet['A2'].data_type, 's')
            self.assertEqual(sheet['B2'].value, 1200)
            self.assertEqual(sheet['B2'].data_type, 'n')
            chart, = sheet._charts
            self.assertEqual(chart.series[0].cat.strRef.f, "'Отчёт'!$A$2:$A$3")
            self.assertEqual(chart.series[0].val.numRef.f, "'Отчёт'!$B$2:$B$3")
            self.assertEqual([point.v for point in chart.series[0].val.numRef.numCache.pt], [1200, 1300])
            details = tuple(workbook['Параметры'].values)
            self.assertIn(('Единицы', 'млн ₽'), details)
            self.assertIn(('Фильтр · metric', 'assets'), details)
            self.assertIn(('Фильтр · currency', 'RUB'), details)
        finally:
            workbook.close()

    @unittest.skipUnless(find_spec('reportlab') and find_spec('pypdf'), 'PDF verification uses ReportLab and pypdf')
    def test_pdf_contains_cyrillic_metadata_and_report_values(self):
        from pypdf import PdfReader

        from lobach_case.report_export import _pdf_font_path

        try:
            _pdf_font_path()
        except ValueError as error:
            self.skipTest(str(error))
        document = PdfReader(BytesIO(export_report(calculated_response(), 'pdf')))
        text = document.pages[0].extract_text()
        for fragment in ('Аналитический отчёт', 'График · Активы', 'млн ₽', '2026-02-28', 'RUB', 'assets', '1200', '1300'):
            self.assertIn(fragment, text)

    @unittest.skipUnless(find_spec('reportlab'), 'install requirements-export.txt for PDF verification')
    def test_pdf_bars_show_all_positive_amounts_from_zero(self):
        from lobach_case.report_export import _export_data, _pdf_chart

        response = calculated_response()
        data = _export_data(replace(response, report=replace(response.report, scenario='comparison')))
        drawing = _pdf_chart(data, 510, 'Helvetica')
        self.assertEqual(drawing.contents[0].valueAxis.valueMin, 0)
        self.assertEqual(drawing.contents[0].data, [[1200, 1300]])

    def test_refusal_and_incomplete_rows_cannot_be_exported(self):
        with self.assertRaises(ValueError):
            export_report({'status': 'refused'}, 'csv')
        payload = asdict(calculated_response())
        del payload['report']['rows'][0]['value']
        with self.assertRaises(ValueError):
            export_report(payload, 'csv')


if __name__ == '__main__':
    unittest.main()
