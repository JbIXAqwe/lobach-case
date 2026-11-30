"""Validate catalog plans, compile read-only SQL templates and build reports."""

import math
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from time import monotonic

from .contracts import (
    AnalysisPlan, AppliedPlan, ClarificationNeeded, ColumnKind, DatasetCatalog, FieldSpec,
    MetricSpec, Period, PlanField, PortError, ReadQuery, Report, ReportColumn, Scalar, TIME_KINDS,
)

MAX_REPORT_ROWS = 1000


@dataclass(frozen=True, slots=True)
class PreparedReport:
    plan: AppliedPlan
    query: ReadQuery
    formula: str
    metric: MetricSpec
    label_kind: ColumnKind
    table: str
    columns: frozenset[str]


def prepare_report(
    catalog: DatasetCatalog, draft: AnalysisPlan, *, clarification: tuple[PlanField, ...] = (),
) -> PreparedReport | ClarificationNeeded:
    if not isinstance(draft, AnalysisPlan):
        raise PortError('invalid_plan')
    fields = {field.option.id: field for field in catalog.fields}
    metrics = {metric.option.id: metric for metric in catalog.metrics}
    time_fields = tuple(field for field in catalog.fields if field.kind in TIME_KINDS)
    if draft.time_field_id is None and len(time_fields) == 1:
        draft = replace(draft, time_field_id=time_fields[0].option.id)

    if draft.scenario not in (None, 'comparison', 'trend', 'structure'):
        raise PortError('invalid_plan')
    metric = metrics.get(draft.metric_id)
    if draft.metric_id is not None and metric is None:
        raise PortError('unknown_metric')
    time_field = fields.get(draft.time_field_id)
    if draft.time_field_id is not None and time_field not in time_fields:
        raise PortError('invalid_plan')
    dimension = fields.get(draft.dimension_id)
    if draft.dimension_id is not None and (dimension is None or not dimension.groupable):
        raise PortError('invalid_plan')
    for item in draft.filters:
        field = fields.get(item.field_id)
        if field is None or not field.filterable or not _valid_value(field.kind, item.value):
            raise PortError('invalid_plan')

    if clarification:
        return ClarificationNeeded(tuple(dict.fromkeys(clarification)), draft)

    required_periods = 2 if draft.scenario == 'comparison' else 1
    missing = []
    if draft.scenario is None:
        missing.append('scenario')
    if metric is None:
        missing.append('metric')
    if not time_fields and (draft.scenario not in (None, 'structure') or draft.periods):
        raise PortError('invalid_data')
    if time_fields:
        if time_field is None:
            missing.append('time_field')
        if len(set(draft.periods)) < required_periods:
            missing.append('period')
    if draft.scenario == 'structure' and dimension is None:
        missing.append('dimension')
    if missing:
        return ClarificationNeeded(tuple(missing), draft)
    if draft.scenario != 'structure' and dimension is not None:
        raise PortError('invalid_plan')

    try:
        plan = AppliedPlan.from_analysis(draft, metric)
    except ValueError:
        raise PortError('invalid_plan') from None
    for item in metric.fixed_filters:
        field = fields.get(item.field_id)
        if field is None or not _valid_value(field.kind, item.value):
            raise PortError('invalid_data')
    return _compile(catalog, fields, metric, plan, time_field, dimension)


def _valid_value(kind: ColumnKind, value: Scalar) -> bool:
    if kind == 'text':
        return isinstance(value, str)
    if kind == 'boolean':
        return type(value) is bool
    if kind in ('integer', 'real'):
        if type(value) is int:
            return -(2 ** 63) <= value < 2 ** 63
        return kind == 'real' and type(value) is float and math.isfinite(value)
    if not isinstance(value, str):
        return False
    try:
        if kind == 'month':
            return date.fromisoformat(f'{value}-01').isoformat()[:7] == value
        if kind == 'datetime':
            return datetime.fromisoformat(value).isoformat() == value
        return kind == 'date' and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _identifier(name: str) -> str:
    if not name or '\x00' in name:
        raise PortError('invalid_data')
    return '"' + name.replace('"', '""') + '"'


def _bounds(period: Period, kind: ColumnKind, *, single_snapshot: bool) -> tuple[str, str]:
    start, end = period.start, period.end_exclusive
    start_date, end_date = date.fromisoformat(start), date.fromisoformat(end)
    if kind == 'month':
        if start_date.day != 1 or end_date.day != 1:
            raise PortError('invalid_plan')
        months = (end_date.year - start_date.year) * 12 + end_date.month - start_date.month
        if single_snapshot and months != 1:
            raise PortError('invalid_plan')
        return start[:7], end[:7]
    if single_snapshot and end_date - start_date != timedelta(days=1):
        raise PortError('invalid_plan')
    return start, end


def _period_label(period: Period) -> str:
    start, end = date.fromisoformat(period.start), date.fromisoformat(period.end_exclusive)
    if end - start == timedelta(days=1):
        return period.start
    if start.day == end.day == 1 and (end.year - start.year) * 12 + end.month - start.month == 1:
        return period.start[:7]
    return f'[{period.start}, {period.end_exclusive})'


def missing_month_ranges(labels: Iterable[Scalar]) -> tuple[tuple[str, str], ...]:
    """Report gaps between observed month buckets without filling in values."""
    try:
        dates = [date.fromisoformat(f'{label}-01') for label in labels]
    except ValueError:
        return ()
    indices = sorted({(month.year - 1) * 12 + month.month - 1 for month in dates})

    def label(index: int) -> str:
        year, month = divmod(index, 12)
        return f'{year + 1:04d}-{month + 1:02d}'

    return tuple((label(left + 1), label(right - 1))
                 for left, right in zip(indices, indices[1:]) if right - left > 1)


def _compile(
    catalog: DatasetCatalog, fields: dict[str, FieldSpec], metric: MetricSpec, plan: AppliedPlan,
    time_field: FieldSpec | None, dimension: FieldSpec | None,
) -> PreparedReport:
    checks = []
    if metric.aggregation == 'sum':
        amount = fields.get(metric.field_id)
        if amount is None or amount.kind not in ('integer', 'real'):
            raise PortError('invalid_data')
        amount_column = f't.{_identifier(amount.column)}'
        formula = f'SUM({amount_column})'
        checks.append(f"SUM(CASE WHEN typeof({amount_column}) IN ('integer', 'real') THEN 0 ELSE 1 END) = 0")
    elif metric.aggregation == 'count_rows' and metric.field_id is None:
        formula = 'COUNT(*)'
    else:
        raise PortError('invalid_data')
    if metric.time_semantics not in ('flow', 'snapshot'):
        raise PortError('invalid_data')
    table = _identifier(catalog.table)
    time_column = f't.{_identifier(time_field.column)}' if time_field else None
    conditions = [f't.{_identifier(fields[item.field_id].column)} = ?' for item in plan.filters]
    snapshot = metric.time_semantics == 'snapshot'
    bounds = [
        _bounds(period, time_field.kind, single_snapshot=snapshot and plan.scenario != 'trend')
        for period in plan.periods
    ] if time_field else []
    prefix = ''
    if plan.scenario == 'comparison':
        prefix = 'WITH periods(position, label, begin_on, end_before) AS (VALUES (1, ?, ?, ?), (2, ?, ?, ?)) '
        label = 'periods.label'
        source = f'periods JOIN main.{table} AS t'
        grouping = 'periods.position, periods.label'
        conditions.extend((f'{time_column} >= periods.begin_on', f'{time_column} < periods.end_before'))
        parameters = tuple(
            part for period, (start, end) in zip(plan.periods, bounds, strict=True)
            for part in (_period_label(period), start, end)
        ) + tuple(item.value for item in plan.filters)
        label_kind = 'text'
    else:
        if dimension is not None:
            label = f't.{_identifier(dimension.column)}'
            label_kind = dimension.kind
        else:
            label = f'substr({time_column}, 1, 7)'
            label_kind = 'month'
            if snapshot and time_field.kind in ('date', 'datetime'):
                checks.append(f'COUNT(DISTINCT {time_column}) = 1')
        source = f'main.{table} AS t'
        grouping = label
        if bounds:
            conditions.extend((f'{time_column} >= ?', f'{time_column} < ?'))
        parameters = tuple(item.value for item in plan.filters) + (bounds[0] if bounds else ())
    order = 'value DESC, label' if plan.scenario == 'structure' else grouping
    extra = f", ({' AND '.join(checks)}) AS valid_group" if checks else ''
    where = f' WHERE {" AND ".join(conditions)}' if conditions else ''
    sql = (
        f'{prefix}SELECT {label} AS label, {formula} AS value{extra} '
        f'FROM {source}{where} '
        f'GROUP BY {grouping} ORDER BY {order} LIMIT ?'
    )
    return PreparedReport(plan, ReadQuery(sql, parameters + (MAX_REPORT_ROWS + 1,)), formula,
                          metric, label_kind, catalog.table, frozenset(field.column for field in catalog.fields))


def execute_report(db: sqlite3.Connection, prepared: PreparedReport, *, deadline: float) -> Report:
    """Guard the dedicated analytical connection for the duration of the SELECT."""
    def authorize(action, name, argument, database, _source):
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and argument in ('sum', 'count', 'substr', 'typeof'):
            return sqlite3.SQLITE_OK
        if (action == sqlite3.SQLITE_READ and database == 'main' and name == prepared.table
                and (not argument or argument in prepared.columns)):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    if monotonic() >= deadline:
        raise PortError('deadline_exceeded')
    db.set_authorizer(authorize)
    db.set_progress_handler(lambda: int(monotonic() >= deadline), 1000)
    try:
        # A gateway can set its own row factory. This query reads positional columns.
        cursor = db.cursor()
        cursor.row_factory = None
        try:
            cursor.execute(prepared.query.sql, prepared.query.parameters)
            rows = cursor.fetchmany(MAX_REPORT_ROWS + 1)
        finally:
            cursor.close()
    except sqlite3.Error:
        code = 'deadline_exceeded' if monotonic() >= deadline else 'query_failed'
        raise PortError(code) from None
    finally:
        db.set_progress_handler(None, 0)
        db.set_authorizer(None)

    if monotonic() >= deadline:
        raise PortError('deadline_exceeded')
    if not rows or (prepared.plan.scenario == 'comparison' and len(rows) != 2):
        raise PortError('no_data')
    if len(rows) > MAX_REPORT_ROWS:
        raise PortError('result_too_large')

    records: list[dict[str, Scalar]] = []
    for label, value, *metadata in rows:
        if prepared.label_kind == 'boolean' and type(label) is int and label in (0, 1):
            label = bool(label)
        if not _valid_value(prepared.label_kind, label) or type(value) not in (int, float):
            raise PortError('invalid_data')
        if isinstance(value, float) and not math.isfinite(value):
            raise PortError('invalid_data')
        if metadata and metadata != [1]:
            raise PortError('invalid_data')
        records.append({'label': label, 'value': value})
    label_name = 'Категория' if prepared.plan.scenario == 'structure' else 'Период'
    value_kind = 'real' if any(type(row['value']) is float for row in records) else 'integer'
    gaps = missing_month_ranges(row['label'] for row in records) if prepared.plan.scenario == 'trend' else ()
    return Report(
        scenario=prepared.plan.scenario, metric=prepared.metric.option.label, unit=prepared.metric.unit,
        columns=(ReportColumn('label', label_name, prepared.label_kind),
                 ReportColumn('value', prepared.metric.option.label, value_kind)), rows=tuple(records),
        missing_month_ranges=gaps,
    )
