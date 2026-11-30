"""Export a validated report to CSV, XLSX and a compact PDF."""

from __future__ import annotations

import csv
import html
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape


def _rows(report: dict) -> list[tuple[str, object]]:
    return [(str(row['label']), row['value']) for row in report['rows']]


def export_csv(report: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.writer(stream)
        writer.writerow(['label', 'value', 'unit', 'currency'])
        for label, value in _rows(report):
            writer.writerow([label, value, report['unit'], report.get('currency') or ''])
    return path


def export_xlsx(report: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [['label', 'value', 'unit', 'currency']]
    rows.extend([label, value, report['unit'], report.get('currency') or ''] for label, value in _rows(report))
    sheet_rows = []
    for row_number, row in enumerate(rows, 1):
        cells = []
        for column, value in enumerate(row, 1):
            ref = f'{chr(64 + column)}{row_number}'
            if isinstance(value, (int, float)):
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>')
        sheet_rows.append(f'<row r="{row_number}">{"".join(cells)}</row>')
    sheet = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + ''.join(sheet_rows) + '</sheetData></worksheet>'
    content_types = '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>'
    workbook = '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Report" sheetId="1" r:id="rId1"/></sheets></workbook>'
    rels = '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', content_types)
        archive.writestr('xl/workbook.xml', workbook)
        archive.writestr('xl/_rels/workbook.xml.rels', rels)
        archive.writestr('xl/worksheets/sheet1.xml', sheet)
    return path


def export_pdf(report: dict, path: Path) -> Path:
    """Write a dependency-free, text-only PDF suitable for report handoff."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"Report: {report.get('scenario', '')}", f"Unit: {report['unit']}"]
    lines.extend(f"{label}: {value}" for label, value in _rows(report))
    def pdf_line(line: str) -> str:
        safe = line.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
        return f'({safe}) Tj 0 -18 Td'

    text = 'BT /F1 12 Tf 50 760 Td ' + ' '.join(pdf_line(line) for line in lines) + ' ET'
    objects = ['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [3 0 R] /Count 1 >>', '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>', '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>', f'<< /Length {len(text.encode())} >>\nstream\n{text}\nendstream']
    output = bytearray(b'%PDF-1.4\n')
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f'{index} 0 obj\n{obj}\nendobj\n'.encode())
    xref = len(output)
    output.extend(f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode())
    output.extend(''.join(f'{offset:010d} 00000 n \n' for offset in offsets[1:]).encode())
    output.extend(f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
    path.write_bytes(output)
    return path


def export_report(report: dict, directory: Path, stem: str = 'report') -> dict[str, Path]:
    return {
        'csv': export_csv(report, directory / f'{stem}.csv'),
        'xlsx': export_xlsx(report, directory / f'{stem}.xlsx'),
        'pdf': export_pdf(report, directory / f'{stem}.pdf'),
    }
