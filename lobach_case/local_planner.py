"""Adapt the existing rule-based planner to the chat contract for offline demos."""

from dataclasses import replace
from time import monotonic

from agent.contracts import (
    AnalysisPlan, ClarificationNeeded, Filter, ModelUsage, Period, PlanningInput, PlanningResult,
    PortError, UnsupportedRequest,
)

from .agent import CURRENCY_NAMES, FILTER_REPLY, RequestIssue, interpret, missing_detail, normalize_question
from .data import Plan


def _legacy(plan: AnalysisPlan | None) -> Plan | None:
    if plan is None or plan.scenario is None:
        return None
    currency = next((item.value for item in plan.filters if item.field_id == 'currency'), None)
    length = 4 if plan.scenario == 'trend' else 7
    return Plan(plan.scenario, plan.metric_id, tuple(p.start[:length] for p in plan.periods), currency)


def _period(label: str) -> Period:
    year = int(label[:4])
    if len(label) == 4:
        return Period(f'{year:04d}-01-01', f'{year + 1:04d}-01-01')
    month = int(label[5:])
    next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
    return Period(f'{label}-01', f'{next_year:04d}-{next_month:02d}-01')


def _decision(plan: Plan) -> AnalysisPlan | ClarificationNeeded:
    try:
        periods = tuple(_period(label) for label in plan.periods)
    except ValueError:
        periods = ()
    draft = AnalysisPlan(
        scenario=plan.scenario, metric_id=plan.metric, time_field_id='period', periods=periods,
        dimension_id='currency' if plan.scenario == 'structure' else None,
        filters=(Filter('currency', plan.currency),) if plan.currency else (),
    )
    if missing_detail(plan) or not periods:
        return ClarificationNeeded(('metric',) if not plan.metric else ('period',), draft)
    return draft


def _compatible_context(plan: AnalysisPlan | None) -> Plan | None:
    legacy = _legacy(plan)
    if legacy is not None:
        rebuilt = _decision(legacy)
        draft = rebuilt.draft if isinstance(rebuilt, ClarificationNeeded) else rebuilt
        if draft == plan:
            return legacy
    return None


def _currency_refinement(request: PlanningInput) -> AnalysisPlan | None:
    context = request.pending_plan or request.previous_plan
    reply = FILTER_REPLY.fullmatch(normalize_question(request.question))
    if context is None or reply is None or 'currency' not in {field.id for field in request.filter_fields}:
        return None
    currency = CURRENCY_NAMES.get(reply['currency'])
    if currency is None:
        return None
    filters = tuple(item for item in context.filters if item.field_id != 'currency')
    return replace(context, filters=(*filters, Filter('currency', currency)))


def _clarify_currency(draft: Plan) -> ClarificationNeeded:
    result = _decision(draft)
    if isinstance(result, ClarificationNeeded):
        return ClarificationNeeded((*result.fields, 'filter'), result.draft)
    return ClarificationNeeded(('filter',), result)


def explicit_balance_decision(request: PlanningInput) -> AnalysisPlan | ClarificationNeeded | None:
    """Resolve the exact balance grammar when the catalog and context fit it."""
    if ({metric.option.id for metric in request.metrics if metric.time_semantics == 'snapshot'}
            != {'assets', 'liabilities'} or len(request.metrics) != 2
            or tuple(field.id for field in request.time_fields) != ('period',)
            or tuple(field.id for field in request.dimensions) != ('currency',)
            or 'currency' not in {field.id for field in request.filter_fields}):
        return None
    if refinement := _currency_refinement(request):
        return refinement
    pending = _compatible_context(request.pending_plan)
    previous = _compatible_context(request.previous_plan) if request.pending_plan is None else None
    try:
        explicit = interpret(request.question, pending, previous)
    except RequestIssue as issue:
        return _clarify_currency(issue.draft) if issue.draft is not None else None
    return _decision(explicit)


class LocalPlanner:
    def plan(self, request: PlanningInput, *, deadline: float) -> PlanningResult:
        if monotonic() >= deadline:
            raise PortError('deadline_exceeded')
        usage = ModelUsage()
        if refinement := _currency_refinement(request):
            return PlanningResult(refinement, usage)
        try:
            plan = interpret(request.question, _legacy(request.pending_plan), _legacy(request.previous_plan))
        except RequestIssue as issue:
            if issue.status == 'refused':
                code = 'unknown_metric' if str(issue).startswith('Метрика отсутствует') else 'unsupported_request'
                return PlanningResult(UnsupportedRequest(code), usage)
            if issue.draft is not None:
                return PlanningResult(_clarify_currency(issue.draft), usage)
            draft = request.pending_plan or request.previous_plan
            fields = ('filter',) if draft is not None and 'валюту фильтра' in str(issue) else ('scenario', 'metric', 'period')
            return PlanningResult(ClarificationNeeded(fields, draft or AnalysisPlan()), usage)

        return PlanningResult(_decision(plan), usage)
