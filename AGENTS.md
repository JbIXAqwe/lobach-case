# Bank Data Agent — контекст для нейросети

Учебное веб-приложение для анализа синтетических банковских данных. Цепочка первого релиза: импорт XLSX → вопрос в чате → структурированный план LLM → проверенный SQL → таблица, график и трассировка. Целевые сценарии — сравнение периодов, помесячная динамика и структура портфеля.

## Как определить свою задачу

1. Открой ветку участника из таблицы ниже и прочитай её файл `assignments/`. Когда дана ссылка на конкретную ветку, сопоставь её с таблицей. Если дана ссылка на весь репозиторий и участник неизвестен, уточни его GitHub-логин.
2. Открой [общий TASKS.md](https://github.com/JbIXAqwe/lobach-case/blob/develop/TASKS.md) в `develop`. Он содержит текущих ответственных, зависимости, свободные задачи и выполненные пункты. Файл в личной ветке описывает объём работы. Текущие статусы берутся из `develop`.
3. Прочитай [контекст проекта](PROJECT_CONTEXT.md), [архитектуру](ARCHITECTURE.md) и [состояние прототипа](PROGRESS.md). Проверь исходники и текущий статус ветки перед изменениями.

| Участник | Ветка | Задание |
| --- | --- | --- |
| `JbIXAqwe` | `feature/jbixa` | [Контракт, агентское ядро и SQL](https://github.com/JbIXAqwe/lobach-case/blob/feature/jbixa/assignments/agent.md) |
| `divanpo` | `feature/divanpo` | [Импорт, данные, чат и история диалогов](https://github.com/JbIXAqwe/lobach-case/blob/feature/divanpo/assignments/divanpo.md) |
| `aleksander-ladilov` | `feature/aleksander-ladilov` | [Эталоны и приёмочные тесты](https://github.com/JbIXAqwe/lobach-case/blob/feature/aleksander-ladilov/assignments/aleksander-ladilov.md) |
| `Ivan-Sysorin` | `feature/ivan-sysorin` | [Отчёты, графики и BI](https://github.com/JbIXAqwe/lobach-case/blob/feature/ivan-sysorin/assignments/ivan-sysorin.md) |
| `ThePumpkinUS` | `feature/thepumpkinus` | [Документация, пилот и защита](https://github.com/JbIXAqwe/lobach-case/blob/feature/thepumpkinus/assignments/thepumpkinus.md) |

## Текущее состояние и границы

- В `lobach_case/` работает консольный прототип на Python и SQLite. Набор из `tests/test_agent.py` проверяет 20 сценариев на разборе вопросов по правилам. Финальная приёмка проводится отдельно с работающей LLM и веб-интерфейсом.
- `AGENT-01` согласует `agent/contracts.py` между ядром, данными и интерфейсом. До согласования смежные участники могут готовить импорт, эталоны, отчёты на данных текущего прототипа и документацию. Изменения общей сигнатуры проходят обсуждение с затронутыми участниками.
- Ядро использует LLM для интерпретации и SQL для расчётов. Только утверждённые операции чтения, синтетические данные и проверенный доступ к наборам и чатам. Ключи передаются через окружение.
- Работа идёт в личных ветках, интеграция — через PR в `develop`. Закрывая задачу, укажи в `TASKS.md` ссылку на результат и способ проверки. Базовый прогон проекта: `python -m unittest discover -s tests -v`.
