"""Local ports for the synthetic console demo. The web app supplies its own ports."""

import sqlite3
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Lock
from time import monotonic

from .contracts import (
    AgentRequest, AgentResponse, ConversationState, DatasetCatalog, DatasetRef, FieldSpec,
    Filter, MetricSpec, Option, PortError, with_saved_trace,
)

DEMO_DATASET = DatasetRef('demo', '1')
DEMO_CATALOG = DatasetCatalog(
    ref=DEMO_DATASET, label='Учебный баланс', table='balances',
    fields=(
        FieldSpec(Option('period', 'Месяц'), 'period', 'month'),
        FieldSpec(Option('metric', 'Вид баланса'), 'metric', 'text'),
        FieldSpec(Option('currency', 'Валюта', 'RUB — рубль, USD — доллар, EUR — евро'),
                  'currency', 'text', groupable=True, filterable=True),
        FieldSpec(Option('amount_rub_m', 'Сумма'), 'amount_rub_m', 'integer'),
    ),
    metrics=(
        MetricSpec(Option('assets', 'Активы'), 'sum', 'млн ₽', 'amount_rub_m',
                   (Filter('metric', 'assets'),), 'snapshot'),
        MetricSpec(Option('liabilities', 'Пассивы'), 'sum', 'млн ₽', 'amount_rub_m',
                   (Filter('metric', 'liabilities'),), 'snapshot'),
    ),
)


class DemoDataGateway:
    def __init__(self, database: Path, *, owner: str) -> None:
        self._database = database
        self._owner = owner

    def get_catalog(self, user_id: str, dataset_id: str, *, deadline: float) -> DatasetCatalog:
        if user_id != self._owner or dataset_id != DEMO_DATASET.id:
            raise PortError('not_found')
        if monotonic() >= deadline:
            raise PortError('deadline_exceeded')
        return DEMO_CATALOG

    @contextmanager
    def open_reader(self, user_id: str, dataset: DatasetRef, *, deadline: float):
        catalog = self.get_catalog(user_id, dataset.id, deadline=deadline)
        if catalog.ref != dataset:
            raise PortError('dataset_changed')
        try:
            database = sqlite3.connect(self._database.resolve().as_uri() + '?mode=ro', uri=True,
                                       timeout=max(0, min(1, deadline - monotonic())))
        except sqlite3.Error:
            raise PortError('invalid_data') from None
        with closing(database):
            yield database


class DemoConversationStore:
    def __init__(self) -> None:
        self._states: dict[tuple[str, str], ConversationState] = {}
        self._turns: dict[tuple[str, str, str], tuple[AgentRequest, AgentResponse]] = {}
        self._lock = Lock()

    def load(self, user_id: str, conversation_id: str, *, deadline: float) -> ConversationState:
        with self._lock:
            if monotonic() >= deadline:
                raise PortError('deadline_exceeded')
            return self._states.get((user_id, conversation_id), ConversationState())

    def _find_turn(self, user_id: str, request: AgentRequest) -> AgentResponse | None:
        previous = self._turns.get((user_id, request.conversation_id, request.turn_id))
        if previous is None:
            return None
        if previous[0] != request:
            raise PortError('conflict')
        return previous[1]

    def find_turn(self, user_id: str, request: AgentRequest, *, deadline: float) -> AgentResponse | None:
        with self._lock:
            if monotonic() >= deadline:
                raise PortError('deadline_exceeded')
            return self._find_turn(user_id, request)

    def save_turn(
        self, user_id: str, request: AgentRequest, response: AgentResponse, *,
        state: ConversationState, deadline: float,
    ) -> AgentResponse:
        chat = (user_id, request.conversation_id)
        key = (*chat, request.turn_id)
        started = monotonic()
        with self._lock:
            if monotonic() >= deadline:
                raise PortError('deadline_exceeded')
            previous = self._find_turn(user_id, request)
            if previous is not None:
                return previous
            current = self._states.get(chat, ConversationState())
            if current.revision != state.revision:
                raise PortError('conflict')
            self._states[chat] = replace(state, revision=state.revision + 1)
            response = with_saved_trace(response, int((monotonic() - started) * 1000))
            self._turns[key] = (request, response)
            return response
