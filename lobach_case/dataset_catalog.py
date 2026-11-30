"""DATA-02: persistent, owner-scoped catalog for validated synthetic datasets."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import monotonic
from uuid import uuid4

from agent.contracts import DatasetCatalog, DatasetRef, FieldSpec, Filter, MetricSpec, Option, PortError
from .data import QUALITY_SQL, seed_database
from .data_dictionary import build_catalog, read_catalog, validate_dictionary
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
    SQL identifiers are accepted. Schemas come from the validated import.
    """

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._registry = self.root / 'catalog.sqlite3'
        with closing(sqlite3.connect(self._registry)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('''CREATE TABLE IF NOT EXISTS datasets (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, revision TEXT NOT NULL,
                label TEXT NOT NULL, row_count INTEGER NOT NULL,
                first_month TEXT NOT NULL, last_month TEXT NOT NULL,
                source_name TEXT NOT NULL, source_bytes INTEGER NOT NULL,
                dictionary TEXT NOT NULL DEFAULT '{}'
            )''')
            db.execute('CREATE INDEX IF NOT EXISTS datasets_owner ON datasets(owner)')
            columns = {item[1] for item in db.execute('PRAGMA table_info(datasets)')}
            if 'profile' not in columns:
                db.execute('ALTER TABLE datasets ADD COLUMN profile TEXT')
            if 'definition' not in columns:
                db.execute('ALTER TABLE datasets ADD COLUMN definition TEXT')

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
        profile = json.loads(row['profile']) if row['profile'] else {}
        return DatasetCard(DatasetRef(row['id'], row['revision']), row['label'],
                           row['row_count'], profile.get('column_count', 4), row['first_month'], row['last_month'],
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

    def dataset_card(self, user_id: str, dataset_id: str, *, deadline: float) -> tuple[DatasetCatalog, DatasetCard, dict]:
        with self._connect(deadline) as db:
            row = self._lookup(db, user_id, dataset_id)
            return self._catalog(row), self._card(row), json.loads(row['profile']) if row['profile'] else {}

    def _register(self, user_id, key, label, source_name, source_bytes, deadline, profile=None):
        revision = uuid4().hex
        ref = DatasetRef(key, revision)
        definition = None
        if profile is not None and profile['table'] != 'balances':
            definition = json.dumps(asdict(build_catalog(ref, label, profile)), ensure_ascii=False)
            count, first, last = profile['row_count'], '', ''
        else:
            path = self.root / (key + '.sqlite3')
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True,
                                         timeout=min(1, _remaining(deadline)))) as data:
                count, first, last = data.execute('SELECT COUNT(*), MIN(period), MAX(period) FROM balances').fetchone()
        with self._connect(deadline) as db, db:
            db.execute('''INSERT INTO datasets (id, owner, revision, label, row_count, first_month,
                       last_month, source_name, source_bytes, profile, definition)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                       (key, _owner(user_id), revision, label, count, first, last, source_name, source_bytes,
                        json.dumps(profile, ensure_ascii=False) if profile is not None else None, definition))
            _remaining(deadline)
        return ref

    def import_dataset(self, user_id: str, source: Path, *, deadline: float,
                       label: str | None = None, source_name: str | None = None,
                       balances: bool = True) -> dict:
        """Import a server-side temporary XLSX path, never a path supplied by the browser."""
        _owner(user_id)
        _remaining(deadline)
        source = Path(source)
        key = uuid4().hex
        destination = self.root / (key + '.sqlite3')
        try:
            result = import_xlsx(source, destination, balances=balances)
            result.pop('database', None)
            if result['status'] != 'ok':
                return result
            source_name = source_name or source.name
            ref = self._register(user_id, key, label or source_name, source_name,
                                 source.stat().st_size, deadline, result)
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

    @staticmethod
    def _catalog(row) -> DatasetCatalog:
        ref = DatasetRef(row['id'], row['revision'])
        catalog = (read_catalog(json.loads(row['definition'])) if row['definition']
                   else DatasetCatalog(ref, row['label'], 'balances', FIELDS, METRICS))
        dictionary = json.loads(row['dictionary'])
        profile = json.loads(row['profile']) if row['profile'] else {}
        timestamps = {column['name'] for column in profile.get('columns', ()) if column['type'] == 'datetime'}

        def option(kind, original):
            return replace(original, **dictionary.get(kind + ':' + original.id, {}))

        return replace(catalog, ref=ref,
                       fields=tuple(replace(f, option=option('field', f.option),
                                            kind='datetime' if f.column in timestamps else f.kind)
                                    for f in catalog.fields),
                       metrics=tuple(replace(m, option=option('metric', m.option)) for m in catalog.metrics))

    def get_catalog(self, user_id: str, dataset_id: str, *, deadline: float) -> DatasetCatalog:
        with self._connect(deadline) as db:
            catalog = self._catalog(self._lookup(db, user_id, dataset_id))
            _remaining(deadline)
            return catalog

    def edit_dictionary(self, user_id: str, dataset: DatasetRef, *, kind: str, item_id: str,
                        label: str, description: str, deadline: float) -> DatasetRef:
        """Edit display metadata only; keep SQL identifiers, types and formulas trusted."""
        if (kind not in ('field', 'metric')
                or not isinstance(label, str) or not label.strip() or len(label) > 200
                or not isinstance(description, str) or len(description) > 2000):
            raise PortError('invalid_input')
        with self._connect(deadline) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = self._lookup(db, user_id, dataset.id)
            if row['revision'] != dataset.revision:
                raise PortError('dataset_changed')
            catalog = self._catalog(row)
            options = catalog.fields if kind == 'field' else catalog.metrics
            if item_id not in {item.option.id for item in options}:
                raise PortError('invalid_input')
            dictionary = json.loads(row['dictionary'])
            dictionary[kind + ':' + item_id] = {'label': label.strip(), 'description': description}
            revision = uuid4().hex
            db.execute('UPDATE datasets SET dictionary=?, revision=? WHERE owner=? AND id=?',
                       (json.dumps(dictionary, ensure_ascii=False), revision, user_id, dataset.id))
            _remaining(deadline)
        return DatasetRef(dataset.id, revision)

    def save_dictionary(self, user_id: str, edited: DatasetCatalog, *, deadline: float) -> DatasetRef:
        with self._connect(deadline) as db, db:
            db.execute('BEGIN IMMEDIATE')
            current = self._catalog(self._lookup(db, user_id, edited.ref.id))
            if current.ref != edited.ref:
                raise PortError('dataset_changed')
            validate_dictionary(current, edited)
            ref = replace(edited.ref, revision=uuid4().hex)
            db.execute("UPDATE datasets SET definition=?, dictionary='{}', revision=? WHERE id=? AND owner=?",
                       (json.dumps(asdict(replace(edited, ref=ref)), ensure_ascii=False), ref.revision, ref.id, user_id))
            _remaining(deadline)
            return ref

    @contextmanager
    def open_reader(self, user_id: str, dataset: DatasetRef, *, deadline: float):
        with self._connect(deadline) as registry:
            row = self._lookup(registry, user_id, dataset.id)
            if row['revision'] != dataset.revision:
                raise PortError('dataset_changed')
            catalog = self._catalog(row)
            path = self.root / (row['id'] + '.sqlite3')
            try:
                db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True,
                                     timeout=min(1, _remaining(deadline)))
            except sqlite3.Error:
                raise PortError('invalid_data') from None
            with closing(db):
                db.execute('PRAGMA query_only=ON')
                db.execute('PRAGMA trusted_schema=OFF')
                db.set_progress_handler(lambda: int(monotonic() >= deadline), 1000)
                db.execute('BEGIN')
                if catalog.table == 'balances' and db.execute(QUALITY_SQL).fetchone():
                    raise PortError('invalid_data')
                # The agent SQL executor installs a stricter query-specific authorizer.
                def authorize(action, table, column, database, _trigger):
                    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION):
                        return sqlite3.SQLITE_OK
                    if action == sqlite3.SQLITE_READ and table == catalog.table:
                        # SQLite omits the database and column names for COUNT(*).
                        if database == 'main' or (database is None and not column):
                            return sqlite3.SQLITE_OK
                    return sqlite3.SQLITE_DENY

                db.set_authorizer(authorize)
                _remaining(deadline)
                yield db
