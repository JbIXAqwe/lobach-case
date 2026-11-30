# CHAT-02 — постоянное хранилище диалогов

`lobach_case.conversation_store.SQLiteConversationStore` реализует порт `ConversationStore` из `agent/contracts.py`. Использует SQLite и JSON стандартной библиотеки Python. Дополнительных зависимостей нет.

## Интеграция

- `create_profile(deadline=...)` создаёт локальный профиль и возвращает ключ входа. `authenticate` проверяет хеш ключа и возвращает доверенный идентификатор профиля.
- `create_chat(user_id, deadline=...)` создаёт чат с UUID и ревизией 0. `list_chats` возвращает только чаты текущего пользователя.
- `load(user_id, conversation_id, deadline=...)` восстанавливает типизированный `ConversationState`, включая выбранный набор и его ревизию, предыдущий и незавершённый планы.
- `save_turn` атомарно сохраняет запрос, ответ с трассировкой и состояние. Повтор того же turn_id с тем же запросом возвращает исходный ответ без новой записи. Иной запрос с тем же ID или устаревшая ревизия возвращают `conflict`.
- `history` восстанавливает сообщения в порядке сохранения. Отчёты, уточнения и отказы возвращаются с исходными типами контракта, в том числе `AppliedPlan` и фактическими фильтрами.
- Неизвестный и чужой чат одинаково возвращают `not_found`. Создание чата — отдельная операция; ядро не создаёт чат по произвольному ID.
- Формат JSON версии 1 с закрытым перечнем типов, без pickle. Дедлайны монотонные, время ожидания блокировки ограничено. Данные и путь файла принадлежат серверу.

Пример использования порта:

```python
from pathlib import Path
from time import monotonic
from lobach_case.conversation_store import SQLiteConversationStore

store = SQLiteConversationStore(Path('runtime/history.sqlite3'))
user_id, key = store.create_profile(deadline=monotonic() + 5)
chat = store.create_chat(user_id, deadline=monotonic() + 5)
state = store.load(user_id, chat.conversation_id, deadline=monotonic() + 5)
```

Веб-чат передаёт `store` в `BankDataAgent`. После входа по ключу можно выбрать существующий чат и продолжить незавершённое уточнение. При смене набора или его ревизии ядро сбрасывает предыдущий план. Ошибки, возникшие до загрузки состояния или при записи, отображаются сразу в чате. [Запуск веб-чата](CHAT-01-preview.md)

## Проверки

```bash
python -m pytest -q tests/test_conversation_store.py tests/test_web_chat.py
```

Проверки покрывают вход и восстановление уточнения в новом сеансе, изоляцию владельцев и чатов, идемпотентность, параллельную запись, дедлайн, откат транзакции и выявление повреждённой истории.
