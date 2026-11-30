# Запуск приложения

Инструкция рассчитана на Windows PowerShell и Python 3.11 или новее. Docker для локального Python-запуска не требуется.

## 1. Подготовка

```powershell
git clone https://github.com/JbIXAqwe/lobach-case.git
cd lobach-case
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
py -3 -m pip install --upgrade pip
py -3 -m pip install -r requirements.txt -r requirements-web.txt -r requirements-export.txt
```

Если PowerShell блокирует активацию окружения, разреши её только для текущего окна:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\.venv\Scripts\Activate.ps1
```

## 2. Быстрая проверка консольного режима

Создай учебную базу и выполни запрос:

```powershell
py -3 -m lobach_case seed
py -3 -m lobach_case ask "Сравни активы за 2026-01 и 2026-06"
```

В результате должны быть значения `2000` и `2750` млн ₽, статус `ok` и трассировка с SQL. Интерактивный режим запускается командой:

```powershell
py -3 -m lobach_case chat
```

Пример уточнения — `Покажи динамику активов`, затем `За 2026` и `Оставь только рублёвые позиции`. Для выхода введи `/exit`.

## 3. Запуск веб-чата

```powershell
py -3 -m streamlit run web_chat.py --server.address 127.0.0.1
```

Открой адрес, который напечатает Streamlit, обычно `http://127.0.0.1:8501`. Создай профиль, выбери демонстрационный набор и отправь вопрос. Веб-чат показывает таблицу, уточнение, ошибку, график и трассировку. Он также позволяет импортировать синтетический XLSX и настроить словарь набора.

## 4. Подключение DeepSeek

Для локальной проверки с настоящей LLM задай ключ в текущем окне PowerShell:

```powershell
$env:DEEPSEEK_API_KEY = Read-Host -MaskInput 'Ключ DeepSeek'
py -3 -X utf8 -m agent --check
```

Для TokenLavka дополнительно укажи шлюз и модель:

```powershell
$env:DEEPSEEK_BASE_URL = 'https://tokenlavka.com/v1'
$env:DEEPSEEK_MODEL = 'deepseek-v4.1-flash'
$env:DEEPSEEK_API_KEY = Read-Host -MaskInput 'Ключ TokenLavka'
py -3 -X utf8 -m agent --check
```

Код выхода `0` означает, что контрольный запрос вернул эталонные значения, SQL и статистику токенов.

## 5. Отчёты и экспорт

Готовые демонстрационные отчёты находятся в `reports/`. Для их пересоздания выполни:

```powershell
py -3 -m generate_reports
```

После получения JSON-ответа агента его можно выгрузить:

```powershell
py -3 -X utf8 -m agent "Покажи динамику активов за 2026, только RUB" | Set-Content -Encoding utf8 report.json
py -3 -X utf8 -m lobach_case.report_export report.json report.csv
py -3 -X utf8 -m lobach_case.report_export report.json report.xlsx
py -3 -X utf8 -m lobach_case.report_export report.json report.pdf
```

## 6. Проверка тестами

```powershell
py -3 -m pytest -q
```

## 7. BI-дашборд

Для BI установи Docker Desktop с включённой поддержкой WSL 2 и Virtual Machine Platform, затем следуй [docs/BI-01.md](BI-01.md). Для консольного режима, веб-чата и тестов Docker не нужен.

## Типовые проблемы

- `py` не найден — установи Python 3.11+ и включи добавление Python в PATH.
- `streamlit` не найден — активируй `.venv` и повтори установку `requirements-web.txt`.
- DeepSeek возвращает ошибку — проверь `DEEPSEEK_API_KEY`, `DEEPSEEK_BASE_URL` и доступность модели.
- Установщик Docker сообщает о Virtual Machine Platform — включи компонент Windows с правами администратора, перезагрузи компьютер и повтори установку Docker Desktop.
