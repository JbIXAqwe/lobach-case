"""Adapt the existing rule-based planner to the chat contract for offline demos."""

from time import monotonic

from agent.contracts import (
    AnalysisPlan, ClarificationNeeded, Filter, ModelUsage, Period, PlanningInput, PlanningResult,
    PortError, UnsupportedRequest,
)

from .agent import RequestIssue, interpret, missing_detail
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


class LocalPlanner:
    def plan(self, request: PlanningInput, *, deadline: float) -> PlanningResult:
        if monotonic() >= deadline:
            raise PortError('deadline_exceeded')
        usage = ModelUsage()
        try:
            plan = interpret(request.question, _legacy(request.pending_plan), _legacy(request.previous_plan))
        except RequestIssue as issue:
            if issue.status == 'refused':
                code = 'unknown_metric' if str(issue).startswith('Метрика отсутствует') else 'unsupported_request'
                return PlanningResult(UnsupportedRequest(code), usage)
            draft = request.pending_plan or request.previous_plan
            fields = ('filter',) if draft is not None and 'валюту фильтра' in str(issue) else ('scenario', 'metric', 'period')
            return PlanningResult(ClarificationNeeded(fields, draft or AnalysisPlan()), usage)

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
            return PlanningResult(ClarificationNeeded(('metric',) if not plan.metric else ('period',), draft), usage)
        return PlanningResult(draft, usage)
