# Задачи команды

## Ветки на GitHub

| Участник | Ветка | Направление | Первая задача |
| --- | --- | --- | --- |
| `JbIXAqwe` | `feature/jbixa` | Агентское ядро, LLM и безопасность | [AGENT-01](https://github.com/JbIXAqwe/lobach-case/blob/feature/jbixa/assignments/agent.md) |
| `divanpo` | `feature/divanpo` | Данные, веб-чат и хранение диалогов | [DATA-01](https://github.com/JbIXAqwe/lobach-case/blob/feature/divanpo/assignments/divanpo.md) |
| `aleksander-ladilov` | `feature/aleksander-ladilov` | Контрольные запросы и эталоны | [QA-01](https://github.com/JbIXAqwe/lobach-case/blob/feature/aleksander-ladilov/assignments/aleksander-ladilov.md) |
| `Ivan-Sysorin` | `feature/ivan-sysorin` | Отчёты, визуализация и BI | [REPORT-01](https://github.com/JbIXAqwe/lobach-case/blob/feature/ivan-sysorin/assignments/ivan-sysorin.md) |
| `ThePumpkinUS` | `feature/thepumpkinus` | Документация, пилот и защита | [DOC-01](https://github.com/JbIXAqwe/lobach-case/blob/feature/thepumpkinus/assignments/thepumpkinus.md) |

`develop` — общая ветка для командной работы. Каждый работает в своей ветке и открывает pull request в `develop`.

Для первого переключения в локальной копии выполни `git fetch origin`, затем `git switch --track origin/ИМЯ_ВЕТКИ`, подставив свою ветку из таблицы. Если она уже есть локально, достаточно `git switch ИМЯ_ВЕТКИ`.

## Как взять задачу

1. Начни с первой задачи своей ветки или выбери пункт из раздела «Свободные задачи». Перед началом проверь зависимости в актуальном `develop`.
2. Для свободной задачи перенеси строку в «Назначенные задачи», укажи свой GitHub-логин и статус «В работе». Открой небольшой PR в `develop` с идентификатором задачи в заголовке. Бронь вступает в силу после слияния. Если задачи хочется поменять, согласуйте обмен и обновите ответственных тем же способом.
3. После выполнения отметь `[x]`, перенеси пункт в «Сделано» и добавь ссылку на PR или проверяемый результат. Если работа меняет состояние прототипа, обнови [PROGRESS.md](PROGRESS.md).

## Назначенные задачи

Ниже указано, что ещё нужно завершить. Реализации и материалы, готовые в персональных ветках, перечислены отдельно.

- [ ] **AGENT-02 · `JbIXAqwe`** — адаптер DeepSeek и управляющий цикл прошли проверки с тестовыми ответами. Для приёмки нужно выполнить один запрос с настоящим ключом командой [`python -m agent --check`](README.md#запуск-с-deepseek). [PR №4](https://github.com/JbIXAqwe/lobach-case/pull/4)
- [ ] **DATA-02 · `divanpo`** — сделать карточку и словарь набора, каталог метрик и авторизованный доступ на чтение. После AGENT-01 и DATA-01.
- [ ] **CHAT-01 · `divanpo`** — предварительный веб-чат в `develop` работает с консольным прототипом. Остаётся подключить ядро DeepSeek по контракту AGENT-01 и проверить сквозной сценарий. [PR №2](https://github.com/JbIXAqwe/lobach-case/pull/2)
- [ ] **CHAT-02 · `divanpo`** — хранить историю и состояние по пользователю и чату. После входа в новый сеанс уточнение продолжает нужный диалог. После AGENT-01.
- [ ] **QA-01 · `aleksander-ladilov`** — прогнать приёмочную матрицу через веб-чат с рабочей LLM и зафиксировать результаты и время. После интеграции CHAT-01, DATA-02, AGENT-02 и AGENT-03.
- [ ] **REPORT-01 · `Ivan-Sysorin`** — три HTML-отчёта собраны на консольном прототипе. Перевести отчёты на согласованный формат с периодами и фильтрами из `trace.plan`, сверить строки и графики. [PR №3](https://github.com/JbIXAqwe/lobach-case/pull/3)
- [ ] **BI-01 · `Ivan-Sysorin`** — подключить BI к учебному набору и показать дашборд с проверяемыми значениями. После DATA-02.
- [ ] **PILOT-01 · `ThePumpkinUS`** — провести замеры на трёх сценариях вручную и с агентом, записать результаты и ограничения, подготовить материалы защиты. После QA-01, REPORT-01 и BI-01.

## Свободные задачи

- [x] **QA-02** — второй набор и каталог доступа реализованы в `feature/aleksander-ladilov` (`lobach_case/datasets.py`), проверки добавлены в `tests/test_free_tasks.py`; для сквозного веб-прогона нужны DATA-02 и CHAT-02.

## Сделано

- [x] **AGENT-01 · `JbIXAqwe`** — закреплён контракт ядра, чата, данных и истории. Проверки форматов ответа и фактических фильтров выполняются командой `python -m unittest discover -s tests -v`. [PR №1](https://github.com/JbIXAqwe/lobach-case/pull/1)
- [x] **AGENT-03 · `JbIXAqwe`** — в `develop` добавлены и проверены на SQLite три разрешённых SQL-шаблона, фильтры и трассировка. Общий прогон выполняется в QA-01. [PR №4](https://github.com/JbIXAqwe/lobach-case/pull/4)
- [x] **EXPORT-01 · `JbIXAqwe`** — экспорт ответа агента в CSV, XLSX и PDF. Строки, единицы, периоды и применённые фильтры сверены. Доступны [команды запуска и функция экспорта](README.md#выгрузка-отчёта) для подключения к веб-чату.
- [x] **DATA-01 · `divanpo`** — импорт синтетических XLSX и диагностика структуры, типов, пропусков и дубликатов в `develop`. [PR №2](https://github.com/JbIXAqwe/lobach-case/pull/2)
- [x] **BASE-01** — создан консольный прототип со сравнением, динамикой, структурой и трассировкой SQL. [Коммит](https://github.com/JbIXAqwe/lobach-case/commit/cfab566f268abb5f68da1147da94a8324216ec7e)
- [x] **BASE-02** — добавлен генератор синтетических данных и пройдены 20 проверок консольной версии. [Тесты](tests/test_agent.py)
- [x] **TEAM-01** — созданы общая и персональные ветки, добавлены контекст проекта, архитектура и журнал прогресса. [Коммит](https://github.com/JbIXAqwe/lobach-case/commit/d0a12a851093d663283fdb1496cdfc6c359db7e8)

## Готово в персональных ветках

- [x] **Подготовка QA-01 · `aleksander-ladilov`** — составлена матрица из 12 расчётов, 4 уточнений и 4 отказов. [Матрица](https://github.com/JbIXAqwe/lobach-case/blob/feature/aleksander-ladilov/QA_ACCEPTANCE_MATRIX.md)
- [x] **Материалы DOC-01 · `ThePumpkinUS`** — подготовлены BRD и C4 для ревью. [BRD](https://github.com/JbIXAqwe/lobach-case/blob/feature/thepumpkinus/BRD.md), [C4](https://github.com/JbIXAqwe/lobach-case/blob/feature/thepumpkinus/C4.md)
- [x] **Подготовка PILOT-01 · `ThePumpkinUS`** — составлены методика, форма замеров и инструкция. [Протокол](https://github.com/JbIXAqwe/lobach-case/blob/feature/thepumpkinus/PILOT.md)

