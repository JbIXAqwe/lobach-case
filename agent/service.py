"""Coordinate planning, clarification, read-only execution and conversation state."""

from contextlib import contextmanager
from dataclasses import replace
from sqlite3 import Error as SQLiteError
from time import monotonic

from .contracts import (
    AgentRequest, AgentResponse, AgentTrace, AnalysisPlan, AppliedPlan, ClarificationNeeded, ClarificationResponse,
    ConversationStore, DataGateway, FailureResponse, ModelAdapter, ModelUsage,
    PlanningInput, PortError, ReportResponse, TIME_KINDS, TraceStep, UnsupportedRequest,
)
from .llm import ModelError
from .sql import execute_report, prepare_report


_QUESTIONS = {
    'scenario': 'Какой отчёт нужен: сравнение, динамика или структура?',
    'metric': 'Какой показатель нужно рассчитать?',
    'time_field': 'Какое поле использовать для определения периода?',
    'period': 'За какой период нужен отчёт?',
    'dimension': 'В каком разрезе показать структуру?',
    'filter': 'Какой фильтр нужно применить?',
}
_PERIOD_QUESTIONS = {
    'comparison': 'Какие два периода сравнить? Если один уже указан, пришлите второй.',
    'trend': 'За какой год или интервал показать динамику?',
    'structure': 'За какой месяц или период показать структуру?',
}
_ERROR_MESSAGES = {
    'not_found': 'Набор данных или диалог не найден.',
    'invalid_input': 'Укажите вопрос, набор и диалог.',
    'invalid_data': ('В данных или словаре метрик есть дефект, поэтому расчёт остановлен. '
                     'Можете выбрать другой набор или загрузить исправленный XLSX?'),
    'dataset_changed': 'Набор данных изменился. Повторите запрос.',
    'unknown_metric': 'Этой метрики нет в словаре набора.',
    'unsupported_request': 'Доступны только аналитические отчёты на чтение.',
    'no_data': 'Нет полного результата за указанный период. Попробуйте другой период или фильтр.',
    'result_too_large': 'Результат слишком большой. Уточните период или фильтры.',
    'invalid_plan': 'Не удалось составить допустимый план. Уточните вопрос, метрику и период.',
    'model_unavailable': 'Модель недоступна. Проверьте настройку подключения и повторите запрос.',
    'query_failed': 'Расчёт не выполнен. Проверьте набор данных и повторите запрос.',
    'history_unavailable': 'Не удалось сохранить или прочитать историю диалога.',
    'conflict': 'Диалог изменился. Обновите его и повторите запрос.',
    'deadline_exceeded': 'Запрос превысил лимит времени.',
}


@contextmanager
def _step(steps: list[TraceStep], stage, deadline: float):
    started = monotonic()
    status = 'error'
    try:
        if started >= deadline:
            raise PortError('deadline_exceeded')
        yield
        if stage != 'save' and monotonic() >= deadline:
            raise PortError('deadline_exceeded')
        status = 'ok'
    finally:
        steps.append(TraceStep(stage, status, int((monotonic() - started) * 1000)))


def _failure(error: PortError, trace: AgentTrace) -> FailureResponse:
    if error.code == 'no_data':
        status = 'no_data'
    elif error.code in ('unsupported_request', 'unknown_metric'):
        status = 'refused'
    else:
        status = 'error'
    return FailureResponse(status, error.code, _ERROR_MESSAGES[error.code], trace)


class BankDataAgent:
    def __init__(self, model: ModelAdapter, data: DataGateway, history: ConversationStore, *, timeout: float = 180):
        if not 0 < timeout <= 180:
            raise ValueError('The agent timeout must be within 180 seconds')
        self._model = model
        self._data = data
        self._history = history
        self._timeout = timeout

    def ask(self, request: AgentRequest, *, user_id: str) -> AgentResponse:
        started = monotonic()
        deadline = started + self._timeout
        steps = []
        catalog = state = plan = query = formula = row_count = None
        usage = ModelUsage()

        def trace() -> AgentTrace:
            return AgentTrace(
                turn_id=request.turn_id, elapsed_ms=int((monotonic() - started) * 1000),
                dataset=catalog.ref if catalog is not None else None,
                source=catalog.label if catalog is not None else None,
                plan=plan, query=query, formula=formula, row_count=row_count,
                steps=tuple(steps), llm=usage,
            )

        try:
            if not all(isinstance(value, str) and value.strip() for value in (
                user_id, request.conversation_id, request.turn_id, request.dataset_id, request.question
            )) or len(request.question) > 4000:
                raise PortError('invalid_input')
            with _step(steps, 'context', deadline):
                state = self._history.load(user_id, request.conversation_id, deadline=deadline)
            with _step(steps, 'catalog', deadline):
                catalog = self._data.get_catalog(user_id, request.dataset_id, deadline=deadline)
                if catalog.ref.id != request.dataset_id:
                    catalog = None
                    raise PortError('not_found')
            replay = getattr(self._history, 'find_turn', None)
            if replay is not None and (saved := replay(user_id, request, deadline=deadline)) is not None:
                return saved
            if state.dataset != catalog.ref:
                state = replace(state, dataset=catalog.ref, previous_plan=None, pending_plan=None)

            with _step(steps, 'plan', deadline):
                result = self._model.plan(PlanningInput(
                    question=request.question, metrics=catalog.metrics,
                    time_fields=tuple(field.option for field in catalog.fields if field.kind in TIME_KINDS),
                    dimensions=tuple(field.option for field in catalog.fields if field.groupable),
                    filter_fields=tuple(field.option for field in catalog.fields if field.filterable),
                    previous_plan=state.previous_plan, pending_plan=state.pending_plan,
                ), deadline=deadline)
                usage = result.usage
                decision = result.decision

            if isinstance(decision, UnsupportedRequest):
                if state.pending_plan is not None:
                    state = replace(state, pending_plan=None)
                raise PortError(decision.code)
            with _step(steps, 'validate', deadline):
                if isinstance(decision, ClarificationNeeded):
                    if not decision.fields or any(field not in _QUESTIONS for field in decision.fields):
                        raise PortError('invalid_plan')
                    plan = decision.draft
                    prepared = prepare_report(catalog, decision.draft, clarification=decision.fields)
                elif isinstance(decision, AnalysisPlan):
                    plan = decision
                    prepared = prepare_report(catalog, decision)
                else:
                    raise PortError('invalid_plan')
                if isinstance(prepared, ClarificationNeeded):
                    plan = prepared.draft
                    state = replace(state, pending_plan=prepared.draft)
                else:
                    plan = prepared.plan

            if isinstance(prepared, ClarificationNeeded):
                questions = {**_QUESTIONS, 'period': _PERIOD_QUESTIONS.get(prepared.draft.scenario, _QUESTIONS['period'])}
                if tuple(field.option.id for field in catalog.fields if field.filterable) == ('currency',):
                    questions['filter'] = 'Какую валюту использовать? Доступны RUB, USD и EUR.'
                message = ' '.join(questions[name] for name in prepared.fields)
                response = ClarificationResponse(message, prepared.fields, trace())
            else:
                with _step(steps, 'sql', deadline):
                    with self._data.open_reader(user_id, catalog.ref, deadline=deadline) as connection:
                        query, formula = prepared.query, prepared.formula
                        report = execute_report(connection, prepared, deadline=deadline)
                with _step(steps, 'result', deadline):
                    row_count = len(report.rows)
                    state = replace(state, previous_plan=decision, pending_plan=None)
                response = ReportResponse(report, trace())
        except (PortError, SQLiteError) as error:
            if isinstance(error, ModelError):
                usage = error.usage
            if isinstance(error, SQLiteError):
                error = PortError('deadline_exceeded' if monotonic() >= deadline else 'query_failed')
            if error.code == 'no_data' and state is not None and isinstance(plan, AppliedPlan):
                state = replace(state, pending_plan=decision)
            response = _failure(error, trace())

        if state is None:
            return response
        try:
            with _step(steps, 'save', deadline):
                saved = self._history.save_turn(user_id, request, response, state=state, deadline=deadline)
                # A failed catalog authorization cannot expose a previously stored report.
                return response if catalog is None and saved.trace.dataset is not None else saved
        except PortError as error:
            return _failure(error, trace())
