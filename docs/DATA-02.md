# DATA-02 — постоянный каталог наборов

`lobach_case.dataset_catalog.SQLiteDataGateway` реализует `DataGateway` из AGENT-01. Дополнительные зависимости не нужны: SQLite из стандартной библиотеки, openpyxl из DATA-01.

## Возможности

- Каждый успешный импорт получает UUID и отдельный файл SQLite. Реестр `catalog.sqlite3` хранит владельца, ревизию, источник, профиль и словарь. Для балансов карточка также хранит диапазон месяцев.
- `list_datasets` и `get_card` возвращают только наборы доверенного пользователя. Карточка не раскрывает путь к файлу.
- `get_catalog` отдаёт типизированные поля и метрики. Для балансов сохраняются `assets` и `liabilities` с фиксированными фильтрами и семантикой месячных снимков. Для прочих схем каталог строится из профиля XLSX.
- `edit_dictionary` меняет названия и описания. Веб-редактор также меняет единицы и выбирает формулу из поддерживаемых агрегаций `sum` и `count_rows`. Идентификаторы SQL, типы и фиксированные фильтры остаются доверенными. Каждое сохранение создаёт новую ревизию.
- `open_reader` проверяет владельца и ревизию, затем открывает SQLite в режиме чтения. Чужой или отсутствующий набор возвращает `not_found`. Старый идентификатор ревизии возвращает `dataset_changed`.

## Пример

```python
from pathlib import Path
from time import monotonic
from lobach_case.dataset_catalog import SQLiteDataGateway

gateway = SQLiteDataGateway(Path('runtime/datasets'))
deadline = monotonic() + 30
ref = gateway.create_demo('demo-user', deadline=deadline)
card = gateway.get_card('demo-user', ref.id, deadline=deadline)
catalog = gateway.get_catalog('demo-user', ref.id, deadline=deadline)
with gateway.open_reader('demo-user', ref, deadline=deadline) as db:
    print(db.execute('SELECT COUNT(*) FROM balances').fetchone()[0])
```

Для импорта сервер передаёт `gateway.import_dataset(user_id, path, deadline=deadline, label='Учебный набор')` с путём к временному XLSX. Для общей схемы используется `balances=False`. Веб-чат разрешает `user_id` по ключу профиля. Дедлайны задаются на шкале `monotonic()`.

## Проверки и ограничения

```sh
python -m pytest -q tests/test_dataset_catalog.py tests/test_web_data.py
```

Проверки покрывают импорт балансов и другой схемы, чтение и запись ревизий, запрет изменений исходной базы, изоляцию профилей и веб-редактор. Для запуска и входа используй [инструкцию к чату](CHAT-01-preview.md).
