"""CHAT-02: persistent owner-scoped dialogue history implementing AGENT-01."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass, fields, replace
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from time import monotonic
from uuid import uuid4

from agent.contracts import (
    AgentRequest, AgentResponse, AgentTrace, AnalysisPlan, AppliedPlan,
    ClarificationResponse, ConversationState, DatasetRef, FailureResponse, Filter,
    ModelUsage, Option, Period, PortError, ReadQuery, Report, ReportColumn,
    ReportResponse, TraceStep, with_saved_trace,
)

# Explicit whitelist; no pickle, imports from stored strings, or executable objects.
_TYPES = {cls.__name__: cls for cls in (
    AgentRequest, AgentTrace, AnalysisPlan, AppliedPlan, ClarificationResponse,
    ConversationState, DatasetRef, FailureResponse, Filter, ModelUsage, Option,
    Period, ReadQuery, Report, ReportColumn, ReportResponse, TraceStep,
)}
_RESPONSES = (ReportResponse, ClarificationResponse, FailureResponse)
_DEFAULT_TITLE = 'Новый чат'


def _encode(value):
    cls = type(value)
    if cls in _TYPES.values():
        return {'type': cls.__name__, 'fields': {
            f.name: _encode(getattr(value, f.name)) for f in fields(value) if f.init
        }}
    if isinstance(value, tuple):
        return {'tuple': [_encode(item) for item in value]}
    if isinstance(value, dict):
        return {'mapping': {key: _encode(item) for key, item in value.items()}}
    if value is None or cls in (str, int, float, bool):
        return value
    raise TypeError('Unsupported history value')


def _decode(value):
    if isinstance(value, dict):
        if set(value) == {'type', 'fields'}:
            cls = _TYPES[value['type']]
            return cls(**{k: _decode(v) for k, v in value['fields'].items()})
        if set(value) == {'tuple'}:
            return tuple(_decode(item) for item in value['tuple'])
        if set(value) == {'mapping'}:
            return {k: _decode(v) for k, v in value['mapping'].items()}
        raise ValueError('Unknown history object')
    if value is None or type(value) in (str, int, float, bool):
        return value
    raise ValueError('Unknown history value')


def _dump(value):
    return json.dumps({'version': 1, 'value': _encode(value)}, ensure_ascii=False,
                      allow_nan=False, sort_keys=True, separators=(',', ':'))


def _load(raw, expected):
    try:
        envelope = json.loads(raw)
        if envelope['version'] != 1:
            raise ValueError('Unknown history format')
        value = _decode(envelope['value'])
        if not isinstance(value, expected):
            raise ValueError('Wrong history object type')
        return value
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise PortError('history_unavailable') from None


def _remaining(deadline):
    left = deadline - monotonic()
    if left <= 0:
        raise PortError('deadline_exceeded')
    return left


def _identity(user_id):
    if not isinstance(user_id, str) or not user_id.strip():
        raise PortError('not_found')
    return user_id


@dataclass(frozen=True)
class ChatCard:
    conversation_id: str
    title: str
    revision: int


@dataclass(frozen=True)
class StoredTurn:
    request: AgentRequest
    response: AgentResponse


class SQLiteConversationStore:
    """The caller must supply a trusted user_id, never a browser-entered identity.

    Chats must be explicitly created; unknown and foreign IDs both return not_found.
    One transaction commits the response and the incremented plan revision together.
    """

    def __init__(self, path: Path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('PRAGMA foreign_keys=ON')
                db.execute('''CREATE TABLE IF NOT EXISTS web_profiles (
                    id TEXT PRIMARY KEY, access_hash TEXT NOT NULL UNIQUE
                )''')
                db.execute('''CREATE TABLE IF NOT EXISTS chats (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL,
                    revision INTEGER NOT NULL, state TEXT NOT NULL
                )''')
                db.execute('CREATE INDEX IF NOT EXISTS chats_owner ON chats(owner)')
                db.execute('''CREATE TABLE IF NOT EXISTS turns (
                    seq INTEGER PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats(id),
                    turn_id TEXT NOT NULL, request TEXT NOT NULL, response TEXT NOT NULL,
                    UNIQUE(chat_id, turn_id)
                )''')
        except sqlite3.Error:
            raise PortError('history_unavailable') from None

    @contextmanager
    def _connect(self, deadline):
        try:
            with closing(sqlite3.connect(self.path, timeout=min(1, _remaining(deadline)))) as db:
                db.row_factory = sqlite3.Row
                db.execute('PRAGMA foreign_keys=ON')
                db.set_progress_handler(lambda: int(monotonic() >= deadline), 1000)
                yield db
        except sqlite3.Error as error:
            if monotonic() >= deadline:
                code = 'deadline_exceeded'
            elif getattr(error, 'sqlite_errorcode', None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                code = 'conflict'
            else:
                code = 'history_unavailable'
            raise PortError(code) from None

    @staticmethod
    def _lookup(db, user_id, conversation_id):
        row = db.execute('SELECT * FROM chats WHERE id=? AND owner=?',
                         (conversation_id, _identity(user_id))).fetchone()
        if row is None:
            raise PortError('not_found')
        return row

    def create_profile(self, *, deadline: float) -> tuple[str, str]:
        user_id, key = uuid4().hex, token_urlsafe(32)
        with self._connect(deadline) as db, db:
            db.execute('INSERT INTO web_profiles VALUES (?, ?)', (user_id, sha256(key.encode()).hexdigest()))
            _remaining(deadline)
        return user_id, key

    def authenticate(self, key: str, *, deadline: float) -> str | None:
        key = key.strip()
        if len(key) != 43:
            return None
        with self._connect(deadline) as db:
            row = db.execute('SELECT id FROM web_profiles WHERE access_hash=?',
                             (sha256(key.encode()).hexdigest(),)).fetchone()
            _remaining(deadline)
        return row['id'] if row else None

    def create_chat(self, user_id: str, *, deadline: float, title: str = _DEFAULT_TITLE) -> ChatCard:
        _identity(user_id)
        if not isinstance(title, str) or not title.strip() or len(title) > 200:
            raise PortError('invalid_input')
        card = ChatCard(uuid4().hex, title.strip(), 0)
        with self._connect(deadline) as db, db:
            db.execute('INSERT INTO chats VALUES (?, ?, ?, ?, ?)',
                       (card.conversation_id, user_id, card.title, 0, _dump(ConversationState())))
            _remaining(deadline)
        return card

    def list_chats(self, user_id: str, *, deadline: float) -> tuple[ChatCard, ...]:
        with self._connect(deadline) as db:
            rows = db.execute('SELECT id,title,revision FROM chats WHERE owner=? ORDER BY rowid DESC',
                              (_identity(user_id),)).fetchall()
            _remaining(deadline)
            return tuple(ChatCard(row['id'], row['title'], row['revision']) for row in rows)

    def load(self, user_id: str, conversation_id: str, *, deadline: float) -> ConversationState:
        with self._connect(deadline) as db:
            row = self._lookup(db, user_id, conversation_id)
            state = _load(row['state'], ConversationState)
            if state.revision != row['revision']:
                raise PortError('history_unavailable')
            _remaining(deadline)
            return state

    def history(self, user_id: str, conversation_id: str, *, deadline: float) -> tuple[StoredTurn, ...]:
        with self._connect(deadline) as db:
            self._lookup(db, user_id, conversation_id)
            rows = db.execute('SELECT request,response FROM turns WHERE chat_id=? ORDER BY seq',
                              (conversation_id,)).fetchall()
            turns = tuple(StoredTurn(_load(row['request'], AgentRequest),
                                     _load(row['response'], _RESPONSES)) for row in rows)
            _remaining(deadline)
            return turns

    @staticmethod
    def _find_turn(db, request: AgentRequest) -> AgentResponse | None:
        existing = db.execute('SELECT request,response FROM turns WHERE chat_id=? AND turn_id=?',
                              (request.conversation_id, request.turn_id)).fetchone()
        if existing is None:
            return None
        if _load(existing['request'], AgentRequest) != request:
            raise PortError('conflict')
        return _load(existing['response'], _RESPONSES)

    def find_turn(self, user_id: str, request: AgentRequest, *, deadline: float) -> AgentResponse | None:
        with self._connect(deadline) as db:
            self._lookup(db, user_id, request.conversation_id)
            response = self._find_turn(db, request)
            _remaining(deadline)
            return response

    def save_turn(self, user_id: str, request: AgentRequest, response: AgentResponse, *,
                  state: ConversationState, deadline: float) -> AgentResponse:
        started = monotonic()
        with self._connect(deadline) as db, db:
            db.execute('BEGIN IMMEDIATE')
            chat = self._lookup(db, user_id, request.conversation_id)
            stored = self._find_turn(db, request)
            if stored is not None:
                _remaining(deadline)
                return stored
            if chat['revision'] != state.revision:
                raise PortError('conflict')
            if (not request.turn_id.strip() or not isinstance(response, _RESPONSES)
                    or response.trace.turn_id != request.turn_id
                    or (state.dataset is not None and state.dataset.id != request.dataset_id
                        and not (isinstance(response, FailureResponse) and response.trace.dataset is None))):
                raise PortError('invalid_input')
            updated = replace(state, revision=state.revision + 1)
            try:
                payload = (_dump(request), _dump(response), _dump(updated))
            except (TypeError, ValueError, RecursionError):
                raise PortError('history_unavailable') from None
            db.execute('INSERT INTO turns(chat_id,turn_id,request,response) VALUES (?,?,?,?)',
                       (request.conversation_id, request.turn_id, payload[0], payload[1]))
            title = chat['title']
            if state.revision == 0 and title == _DEFAULT_TITLE:
                title = ' '.join(request.question.split())[:60] or title
            db.execute('UPDATE chats SET revision=?,state=?,title=? WHERE id=? AND owner=?',
                       (updated.revision, payload[2], title, request.conversation_id, user_id))
            response = with_saved_trace(response, int((monotonic() - started) * 1000))
            db.execute('UPDATE turns SET response=? WHERE chat_id=? AND turn_id=?',
                       (_dump(response), request.conversation_id, request.turn_id))
            _remaining(deadline)
        return response
