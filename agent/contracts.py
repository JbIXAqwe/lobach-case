"""AGENT-01 contracts for integrating the chat, agent, data catalog and history.

The application supplies a trusted user ID separately from the chat request.
Adapters honor the caller's absolute monotonic deadline in seconds. The agent
owns the end-to-end time budget and validates every model decision.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from datetime import date
from sqlite3 import Connection
from typing import Literal, Protocol, TypeAlias


Scalar: TypeAlias = str | int | float | bool | None
Scenario: TypeAlias = Literal['comparison', 'trend', 'structure']
ColumnKind: TypeAlias = Literal['text', 'integer', 'real', 'boolean', 'date', 'datetime', 'month']
TIME_KINDS = ('date', 'datetime', 'month')
PlanField: TypeAlias = Literal['scenario', 'metric', 'time_field', 'period', 'dimension', 'filter']
FailureCode: TypeAlias = Literal[
    'not_found', 'invalid_input', 'invalid_data', 'dataset_changed', 'unknown_metric',
    'unsupported_request', 'no_data', 'result_too_large', 'invalid_plan',
    'model_unavailable', 'query_failed', 'history_unavailable', 'conflict', 'deadline_exceeded',
]


@dataclass(frozen=True, slots=True)
class AgentRequest:
    conversation_id: str
    turn_id: str
    dataset_id: str
    question: str


@dataclass(frozen=True, slots=True)
class DatasetRef:
    """Identify the exact revision used for planning and reading."""

    id: str
    revision: str


@dataclass(frozen=True, slots=True)
class Period:
    """ISO calendar dates. The start is inclusive and the end is exclusive."""

    start: str
    end_exclusive: str

    def __post_init__(self) -> None:
        try:
            start = date.fromisoformat(self.start)
            end = date.fromisoformat(self.end_exclusive)
        except (TypeError, ValueError) as error:
            raise ValueError('Period boundaries must be calendar dates in YYYY-MM-DD format') from error
        if start.isoformat() != self.start or end.isoformat() != self.end_exclusive:
            raise ValueError('Period boundaries must use YYYY-MM-DD format')
        if start >= end:
            raise ValueError('Period end must be after its start')


@dataclass(frozen=True, slots=True)
class Filter:
    """An equality filter on a catalog field with a typed, non-null value."""

    field_id: str
    value: str | int | float | bool


@dataclass(frozen=True, slots=True)
class Option:
    id: str
    label: str
    description: str = ''


@dataclass(frozen=True, slots=True)
class FieldSpec:
    option: Option
    column: str
    kind: ColumnKind
    groupable: bool = False
    filterable: bool = False


@dataclass(frozen=True, slots=True)
class MetricSpec:
    """A catalog metric built from a supported aggregation and logical field IDs.

    Row counts omit field_id. Snapshot metrics require one source snapshot
    per output bucket unless the catalog and compiler define a roll-up rule.
    """

    option: Option
    aggregation: Literal['sum', 'count_rows']
    unit: str
    field_id: str | None = None
    fixed_filters: tuple[Filter, ...] = ()
    time_semantics: Literal['flow', 'snapshot'] = 'flow'


@dataclass(frozen=True, slots=True)
class DatasetCatalog:
    """Trusted SQL names and approved business metadata for one authorized dataset."""

    ref: DatasetRef
    label: str
    table: str
    fields: tuple[FieldSpec, ...]
    metrics: tuple[MetricSpec, ...]


@dataclass(frozen=True, slots=True)
class AnalysisPlan:
    """Proposed parameters using catalog IDs. Missing values support clarification.

    Time-based execution requires a confirmed time field and two distinct periods
    for comparison, or one period for trend or structure. Trend groups by month.
    A structure of data without a time field uses all available records.
    Structure requires a confirmed dimension. Fixed metric filters also apply.
    """

    scenario: Scenario | None = None
    metric_id: str | None = None
    time_field_id: str | None = None
    periods: tuple[Period, ...] = ()
    dimension_id: str | None = None
    filters: tuple[Filter, ...] = ()


@dataclass(frozen=True, slots=True)
class AppliedPlan:
    """The complete plan passed to the SQL compiler and recorded in the trace."""

    scenario: Scenario
    metric_id: str
    time_field_id: str | None
    periods: tuple[Period, ...]
    dimension_id: str | None
    filters: tuple[Filter, ...]

    @classmethod
    def from_analysis(cls, plan: AnalysisPlan, metric: MetricSpec) -> AppliedPlan:
        """Combine fixed and requested filters as AND predicates for the query."""
        if plan.scenario is None or plan.metric_id != metric.option.id:
            raise ValueError('An applied plan requires a scenario and the selected catalog metric')
        period_count = 2 if plan.scenario == 'comparison' else 1
        if plan.time_field_id is None:
            if plan.scenario != 'structure':
                raise ValueError('This scenario requires a time field')
            period_count = 0
        if len(plan.periods) != period_count or len(set(plan.periods)) != period_count:
            raise ValueError('The applied plan must have distinct periods for its scenario')
        if plan.scenario == 'structure' and plan.dimension_id is None:
            raise ValueError('A structure report requires a dimension')

        return cls(
            scenario=plan.scenario,
            metric_id=metric.option.id,
            time_field_id=plan.time_field_id,
            periods=plan.periods,
            dimension_id=plan.dimension_id,
            filters=tuple(dict.fromkeys((*metric.fixed_filters, *plan.filters))),
        )


@dataclass(frozen=True, slots=True)
class ConversationState:
    """Plan context for one chat. Reuse requires a matching dataset revision."""

    revision: int = 0
    dataset: DatasetRef | None = None
    previous_plan: AnalysisPlan | None = None
    pending_plan: AnalysisPlan | None = None


@dataclass(frozen=True, slots=True)
class PlanningInput:
    """Logical metadata and relevant plans to give the model for this turn."""

    question: str
    metrics: tuple[MetricSpec, ...]
    time_fields: tuple[Option, ...]
    dimensions: tuple[Option, ...]
    filter_fields: tuple[Option, ...]
    previous_plan: AnalysisPlan | None = None
    pending_plan: AnalysisPlan | None = None


@dataclass(frozen=True, slots=True)
class ClarificationNeeded:
    fields: tuple[PlanField, ...]
    draft: AnalysisPlan


@dataclass(frozen=True, slots=True)
class UnsupportedRequest:
    code: Literal['unknown_metric', 'unsupported_request']


@dataclass(frozen=True, slots=True)
class ModelUsage:
    """Token counts are None when the provider does not report them."""

    calls: int = 0
    elapsed_ms: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class PlanningResult:
    decision: AnalysisPlan | ClarificationNeeded | UnsupportedRequest
    usage: ModelUsage


@dataclass(frozen=True, slots=True)
class ReadQuery:
    """The agent's compiled SQL template and its separately bound values."""

    sql: str
    parameters: tuple[Scalar, ...] = ()


@dataclass(frozen=True, slots=True)
class TraceStep:
    stage: Literal['catalog', 'context', 'plan', 'validate', 'sql', 'result', 'save']
    status: Literal['ok', 'error']
    elapsed_ms: int


@dataclass(frozen=True, slots=True)
class AgentTrace:
    """Trace for the authorized caller, excluding credentials and file paths."""

    turn_id: str
    elapsed_ms: int
    dataset: DatasetRef | None = None
    source: str | None = None
    plan: AnalysisPlan | AppliedPlan | None = None
    query: ReadQuery | None = None
    formula: str | None = None
    row_count: int | None = None
    steps: tuple[TraceStep, ...] = ()
    llm: ModelUsage = field(default_factory=ModelUsage)

    def __post_init__(self) -> None:
        if self.query is not None and not isinstance(self.plan, AppliedPlan):
            raise ValueError('A SQL trace requires the applied plan with its effective filters')


@dataclass(frozen=True, slots=True)
class ReportColumn:
    key: str
    label: str
    kind: ColumnKind


@dataclass(frozen=True, slots=True)
class Report:
    """Calculated records keyed by ReportColumn.key. Dates use ISO strings."""

    scenario: Scenario
    metric: str
    unit: str
    columns: tuple[ReportColumn, ...]
    rows: tuple[dict[str, Scalar], ...]
    missing_month_ranges: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        column_keys = {column.key for column in self.columns}
        if len(column_keys) != len(self.columns):
            raise ValueError('Report column keys must be unique')
        if any(row.keys() != column_keys for row in self.rows):
            raise ValueError('Each report row must match the declared column keys')


@dataclass(frozen=True, slots=True)
class ReportResponse:
    report: Report
    trace: AgentTrace
    status: Literal['ok'] = field(init=False, default='ok')


@dataclass(frozen=True, slots=True)
class ClarificationResponse:
    message: str
    fields: tuple[PlanField, ...]
    trace: AgentTrace
    options: tuple[Option, ...] = ()
    status: Literal['clarification'] = field(init=False, default='clarification')


@dataclass(frozen=True, slots=True)
class FailureResponse:
    status: Literal['no_data', 'refused', 'error']
    code: FailureCode
    message: str
    trace: AgentTrace


AgentResponse: TypeAlias = ReportResponse | ClarificationResponse | FailureResponse


def with_saved_trace(response: AgentResponse, elapsed_ms: int) -> AgentResponse:
    trace = response.trace
    return replace(response, trace=replace(
        trace, elapsed_ms=trace.elapsed_ms + elapsed_ms, steps=(*trace.steps, TraceStep('save', 'ok', elapsed_ms)),
    ))


class PortError(RuntimeError):
    """An expected port failure. The agent maps its code to a user-facing message."""

    def __init__(self, code: FailureCode) -> None:
        super().__init__(code)
        self.code = code


class AgentService(Protocol):
    """Application entry point. The caller resolves user_id on the server."""

    def ask(self, request: AgentRequest, *, user_id: str) -> AgentResponse: ...


class DataGateway(Protocol):
    """Resolve authorized datasets and open their underlying SQLite sources."""

    def get_catalog(self, user_id: str, dataset_id: str, *, deadline: float) -> DatasetCatalog:
        """Report an inaccessible dataset as not_found, including missing IDs."""
        ...

    def open_reader(
        self, user_id: str, dataset: DatasetRef, *, deadline: float
    ) -> AbstractContextManager[Connection]:
        """Recheck access and revision, then yield a read-only SQLite connection."""
        ...


class ConversationStore(Protocol):
    """Authorize by user and chat, and persist dialogue history with plan state."""

    def load(self, user_id: str, conversation_id: str, *, deadline: float) -> ConversationState:
        """An empty authorized chat starts at revision zero."""
        ...

    def find_turn(self, user_id: str, request: AgentRequest, *, deadline: float) -> AgentResponse | None:
        """Return a stored response for the same request, or raise conflict on ID reuse."""
        ...

    def save_turn(
        self, user_id: str, request: AgentRequest, response: AgentResponse, *,
        state: ConversationState, deadline: float
    ) -> AgentResponse:
        """Save history and state atomically, checking state.revision before updating.

        A repeat with the same user, chat, turn ID and input returns the stored
        response. Reusing the ID with different input or a stale revision fails
        with conflict. Advance the revision once for a newly saved turn.
        """
        ...


class ModelAdapter(Protocol):
    """Interpret a question with an LLM and produce a structured decision."""

    def plan(self, request: PlanningInput, *, deadline: float) -> PlanningResult: ...
