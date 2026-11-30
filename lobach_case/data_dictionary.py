"""DATA-02: build and validate a dictionary for the supported SQL templates."""

from dataclasses import replace

from agent.contracts import DatasetCatalog, DatasetRef, FieldSpec, Filter, MetricSpec, Option, PortError


_KINDS = {'integer': 'integer', 'number': 'real', 'date': 'date', 'datetime': 'datetime',
          'text': 'text', 'boolean': 'boolean'}


def build_catalog(ref: DatasetRef, label: str, profile: dict) -> DatasetCatalog:
    fields = tuple(
        FieldSpec(Option(f'field_{i}', column['name']), column['name'], column.get('calendar_kind') or _KINDS[column['type']],
                  groupable=True, filterable=True)
        for i, column in enumerate(profile['columns'], 1)
    )
    metrics = (MetricSpec(Option('row_count', 'Количество строк'), 'count_rows', 'строк'),) + tuple(
        MetricSpec(Option(f'sum_{field.option.id}', f'Сумма · {field.option.label}'), 'sum', 'ед.', field.option.id)
        for field in fields if field.kind in ('integer', 'real')
    )
    return DatasetCatalog(ref, label, profile['table'], fields, metrics)


def read_catalog(data: dict) -> DatasetCatalog:
    fields = tuple(FieldSpec(**{**field, 'option': Option(**field['option'])}) for field in data['fields'])
    metrics = tuple(MetricSpec(**{
        **metric, 'option': Option(**metric['option']),
        'fixed_filters': tuple(Filter(**item) for item in metric['fixed_filters']),
    }) for metric in data['metrics'])
    return DatasetCatalog(DatasetRef(**data['ref']), data['label'], data['table'], fields, metrics)


def validate_dictionary(original: DatasetCatalog, edited: DatasetCatalog) -> None:
    if (original.label, original.table) != (edited.label, edited.table):
        raise PortError('invalid_data')
    if len(original.fields) != len(edited.fields) or len(original.metrics) != len(edited.metrics):
        raise PortError('invalid_data')
    for old, field in zip(original.fields, edited.fields, strict=True):
        if replace(field, option=old.option) != old or field.option.id != old.option.id:
            raise PortError('invalid_data')
    numeric_fields = {field.option.id for field in edited.fields if field.kind in ('real', 'integer')}
    for old, metric in zip(original.metrics, edited.metrics, strict=True):
        if (metric.option.id != old.option.id or metric.fixed_filters != old.fixed_filters
                or not metric.unit.strip() or len(metric.unit) > 50
                or metric.time_semantics not in ('flow', 'snapshot')
                or metric.aggregation not in ('sum', 'count_rows')
                or (metric.aggregation == 'sum' and metric.field_id not in numeric_fields)
                or (metric.aggregation == 'count_rows' and metric.field_id is not None)):
            raise PortError('invalid_data')
    for entry in (*edited.fields, *edited.metrics):
        if not entry.option.label.strip() or len(entry.option.label) > 160 or len(entry.option.description) > 400:
            raise PortError('invalid_data')
