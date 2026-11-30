"""DATA-02: persistent, owner-scoped catalog for validated bank balance datasets."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from uuid import uuid4

from agent.contracts import DatasetCatalog, DatasetRef, FieldSpec, Filter, MetricSpec, Option, PortError
from .data import seed_database
from .xlsx_import import import_xlsx


FIELDS = (
    FieldSpec(Option('period', 'Месяц', 'Месячный срез YYYY-MM'), 'period', 'month'),
    FieldSpec(Option('metric', 'Вид баланса', 'assets или liabilities'), 'metric', 'text'),
    FieldSpec(Option('currency', 'Валюта', 'RUB, USD, EUR'), 'currency', 'text', True, True),
    FieldSpec(Option('amount_rub_m', 'Сумма', 'Эквивалент в млн ₽'), 'amount_rub_m', 'integer'),
)
METRICS = (
    MetricSpec(Option('assets', 'Активы'), 'sum', 'млн ₽', 'amount_rub_m',
               (Filter('metric', 'assets'),), 'snapshot'),
    MetricSpec(Option('liabilities', 'Пассивы'), 'sum', 'млн ₽', 'amount_rub_m',
               (Filter('metric', 'liabilities'),), 'snapshot'),
)


@dataclass(frozen=True)
class DatasetCard:
    ref: DatasetRef
    label: str
    row_count: int
    column_count: int
    first_month: str
    last_month: str
    source_name: str
    source_bytes: int


def _remaining(deadline: float) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise PortError('deadline_exceeded')
    return remaining


def _owner(user_id: str) -> str:
    if not isinstance(user_id, str) or not user_id.strip():
        raise PortError('not_found')
    return user_id


class SQLiteDataGateway:
    """Server-owned storage root; user_id must come from trusted authentication.

    A new import always receives a new UUID. Dataset files are immutable through
    this API; dictionary edits create a new catalog revision. No client paths or
    SQL identifiers are accepted. Only the validated balance schema is exposed.
    """

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._registry = self.root / 'catalog.sqlite3'
        with closing(sqlite3.connect(self._registry)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS datasets (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, revision TEXT NOT NULL,
                label TEXT NOT NULL, row_count INTEGER NOT NULL,
                first_month TEXT NOT NULL, last_month TEXT NOT NULL,
                source_name TEXT NOT NULL, source_bytes INTEGER NOT NULL,
                dictionary TEXT NOT NULL DEFAULT '{}'
            )''')
            db.execute('CREATE INDEX IF NOT EXISTS datasets_owner ON datasets(owner)')

    @contextmanager
    def _connect(self, deadline: float):
        try:
            with closing(sqlite3.connect(self._registry, timeout=min(1, _remaining(deadline)))) as db:
                db.row_factory = sqlite3.Row
                db.set_progress_handler(lambda: int(monotonic() >= deadline), 1000)
                yield db
        except sqlite3.Error:
            code = 'deadline_exceeded' if monotonic() >= deadline else 'invalid_data'
            raise PortError(code) from None

    def _lookup(self, db, user_id, dataset_id):
        row = db.execute('SELECT * FROM datasets WHERE owner = ? AND id = ?',
                         (_owner(user_id), dataset_id)).fetchone()
        if row is None:
            raise PortError('not_found')
        return row

    @staticmethod
    def _card(row):
        return DatasetCard(DatasetRef(row['id'], row['revision']), row['label'],
                           row['row_count'], 4, row['first_month'], row['last_month'],
                           row['source_name'], row['source_bytes'])

    def list_datasets(self, user_id: str, *, deadline: float) -> tuple[DatasetCard, ...]:
        with self._connect(deadline) as db:
            rows = db.execute('SELECT * FROM datasets WHERE owner = ? ORDER BY label, id',
                              (_owner(user_id),)).fetchall()
            _remaining(deadline)
            return tuple(self._card(row) for row in rows)

    def get_card(self, user_id: str, dataset_id: str, *, deadline: float) -> DatasetCard:
        with self._connect(deadline) as db:
            card = self._card(self._lookup(db, user_id, dataset_id))
            _remaining(deadline)
            return card

    def _register(self, user_id, key, label, source_name, source_bytes, deadline):
        path = self.root / (key + '.sqlite3')
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True,
                                     timeout=min(1, _remaining(deadline)))) as data:
            count, first, last = data.execute('SELECT COUNT(*), MIN(period), MAX(period) FROM balances').fetchone()
        revision = uuid4().hex
        with self._connect(deadline) as db, db:
            db.execute('INSERT INTO datasets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                       (key, _owner(user_id), revision, label, count, first, last, source_name, source_bytes, '{}'))
            _remaining(deadline)
        return DatasetRef(key, revision)

    def import_dataset(self, user_id: str, source: Path, *, deadline: float,
                       label: str | None = None) -> dict:
        """Import a server-side temporary XLSX path, never a path supplied by the browser."""
        _owner(user_id)
        _remaining(deadline)
        source = Path(source)
        key = uuid4().hex
        destination = self.root / (key + '.sqlite3')
        try:
            result = import_xlsx(source, destination, balances=True)
            result.pop('database', None)
            if result['status'] != 'ok':
                return result
            ref = self._register(user_id, key, label or source.name, source.name,
                                 source.stat().st_size, deadline)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
        return {**result, 'dataset_id': ref.id, 'revision': ref.revision}

    def create_demo(self, user_id: str, *, deadline: float) -> DatasetRef:
        _owner(user_id)
        _remaining(deadline)
        key = uuid4().hex
        path = self.root / (key + '.sqlite3')
        try:
            seed_database(path)
            return self._register(user_id, key, 'Демонстрационные балансы', 'generator', 0, deadline)
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    def get_catalog(self, user_id: str, dataset_id: str, *, deadline: float) -> DatasetCatalog:
        from dataclasses import replace
        with self._connect(deadline) as db:
            row = self._lookup(db, user_id, dataset_id)
            dictionary = json.loads(row['dictionary'])
            def option(kind, original):
                edits = dictionary.get(kind + ':' + original.id, {})
                return replace(original, **edits)
            fields = tuple(replace(f, option=option('field', f.option)) for f in FIELDS)
            metrics = tuple(replace(m, option=option('metric', m.option)) for m in METRICS)
            _remaining(deadline)
            return DatasetCatalog(DatasetRef(row['id'], row['revision']), row['label'], 'balances', fields, metrics)

    def edit_dictionary(self, user_id: str, dataset: DatasetRef, *, kind: str, item_id: str,
                        label: str, description: str, deadline: float) -> DatasetRef:
        """Edit display metadata only; keep SQL identifiers, types and formulas trusted."""
        options = {'field': FIELDS, 'metric': METRICS}
        if (kind not in options or item_id not in {x.option.id for x in options[kind]}
                or not isinstance(label, str) or not label.strip() or len(label) > 200
                or not isinstance(description, str) or len(description) > 2000):
            raise PortError('invalid_input')
        with self._connect(deadline) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = self._lookup(db, user_id, dataset.id)
            if row['revision'] != dataset.revision:
                raise PortError('dataset_changed')
            dictionary = json.loads(row['dictionary'])
            dictionary[kind + ':' + item_id] = {'label': label.strip(), 'description': description}
            revision = uuid4().hex
            db.execute('UPDATE datasets SET dictionary=?, revision=? WHERE owner=? AND id=?',
                       (json.dumps(dictionary, ensure_ascii=False), revision, user_id, dataset.id))
            _remaining(deadline)
        return DatasetRef(dataset.id, revision)

    @contextmanager
    def open_reader(self, user_id: str, dataset: DatasetRef, *, deadline: float):
        with self._connect(deadline) as registry:
            row = self._lookup(registry, user_id, dataset.id)
            if row['revision'] != dataset.revision:
                raise PortError('dataset_changed')
            path = self.root / (row['id'] + '.sqlite3')
            try:
                db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True,
                                     timeout=min(1, _remaining(deadline)))
            except sqlite3.Error:
                raise PortError('invalid_data') from None
            with closing(db):
                db.execute('PRAGMA query_only=ON')
                db.execute('PRAGMA trusted_schema=OFF')
                # The agent SQL executor installs a stricter query-specific authorizer.
                allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
                db.set_authorizer(lambda action, *_: sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY)
                db.set_progress_handler(lambda: int(monotonic() >= deadline), 1000)
                _remaining(deadline)
                yield db
