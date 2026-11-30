import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


Scenario = Literal['comparison', 'trend', 'structure']
UNIT = 'млн ₽'
METRICS = {'assets': 'Активы', 'liabilities': 'Пассивы'}
CURRENCIES = ('RUB', 'USD', 'EUR')
FORMULA = 'SUM(amount_rub_m) по группе'


@dataclass(frozen=True)
class Plan:
    scenario: Scenario
    metric: str | None = None
    periods: tuple[str, ...] = ()
    currency: str | None = None


def seed_database(path: Path) -> None:
    """Create a new demo database from fixed, independently verifiable inputs."""
    path.touch(exist_ok=False)
    starting_balance = {'assets': (1200, 600, 200), 'liabilities': (900, 400, 100)}
    increments = {'assets': (100, 30, 20), 'liabilities': (80, 25, 10)}
    rows = [
        (f'2026-{month + 1:02d}', metric, currency, initial + month * increment)
        for month in range(6)
        for metric in METRICS
        for currency, initial, increment in zip(CURRENCIES, starting_balance[metric], increments[metric])
    ]

    try:
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute('''
                CREATE TABLE balances (
                    period TEXT NOT NULL,
                    metric TEXT NOT NULL CHECK (metric IN ('assets', 'liabilities')),
                    currency TEXT NOT NULL CHECK (currency IN ('RUB', 'USD', 'EUR')),
                    amount_rub_m INTEGER NOT NULL CHECK (
                        typeof(amount_rub_m) = 'integer' AND amount_rub_m >= 0
                    ),
                    PRIMARY KEY (period, metric, currency)
                ) WITHOUT ROWID
            ''')
            connection.executemany('INSERT INTO balances VALUES (?, ?, ?, ?)', rows)
    except Exception:
        path.unlink()
        raise


QUERY_TEMPLATES = {
    'comparison': '''
        SELECT period AS label, SUM(amount_rub_m) AS value
        FROM balances
        WHERE metric = ? AND period IN (?, ?) AND (? IS NULL OR currency = ?)
        GROUP BY period ORDER BY period
    ''',
    'trend': '''
        SELECT period AS label, SUM(amount_rub_m) AS value
        FROM balances
        WHERE metric = ? AND substr(period, 1, 4) = ? AND (? IS NULL OR currency = ?)
        GROUP BY period ORDER BY period
    ''',
    'structure': '''
        SELECT currency AS label, SUM(amount_rub_m) AS value
        FROM balances
        WHERE metric = ? AND period = ? AND (? IS NULL OR currency = ?)
        GROUP BY currency ORDER BY value DESC, currency
    ''',
}

QUALITY_SQL = '''
    SELECT 1
    FROM balances
    GROUP BY period
    HAVING COUNT(*) <> 6
        OR COUNT(DISTINCT metric || ':' || currency) <> 6
        OR SUM(CASE WHEN period GLOB '[1-9][0-9][0-9][0-9]-[0-9][0-9]'
                         AND substr(period, 6, 2) BETWEEN '01' AND '12'
                         AND metric IN ('assets', 'liabilities')
                         AND currency IN ('RUB', 'USD', 'EUR')
                         AND typeof(amount_rub_m) = 'integer' AND amount_rub_m >= 0
                    THEN 0 ELSE 1 END) <> 0
    LIMIT 1
'''.strip()


class DataQualityError(Exception):
    pass


def read_balances(path: Path, sql: str, parameters: tuple) -> list[dict]:
    """Read balances through an allowlist of application-owned SQL templates."""
    if sql not in {template.strip() for template in QUERY_TEMPLATES.values()}:
        raise ValueError('Unsupported balance query')

    with closing(sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute('BEGIN')
        if connection.execute(QUALITY_SQL).fetchone():
            raise DataQualityError('Некорректный или неполный срез данных за месяц.')
        return [dict(row) for row in connection.execute(sql, parameters)]
