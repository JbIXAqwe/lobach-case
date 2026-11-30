import re
import sqlite3
from dataclasses import asdict, replace
from pathlib import Path
from time import perf_counter

from .data import FORMULA, METRICS, QUERY_TEMPLATES, UNIT, DataQualityError, Plan, read_balances


YEAR = r'[1-9][0-9]{3}'
MONTH = rf'{YEAR}-(?:0[1-9]|1[0-2])'
METRIC = r'(?:\s+(?:объема\s+)?(?P<metric>[а-я-]+))?'
QUESTIONS = {
    'comparison': re.compile(rf'(?:сравни(?:те)?|сравнение){METRIC}(?: за (?P<period>{MONTH})(?: и (?P<second>{MONTH}))?)?'),
    'trend': re.compile(rf'(?:покажи(?:те)? )?динамик[ау]{METRIC}(?: по месяцам)?(?: за (?P<period>{YEAR}))?'),
    'structure': re.compile(rf'(?:покажи(?:те)? )?структур[ау]{METRIC}(?: по валютам)?(?: за (?P<period>{MONTH}))?'),
}
METRIC_NAMES = {
    'активы': 'assets', 'активов': 'assets',
    'пассивы': 'liabilities', 'пассивов': 'liabilities',
}
CURRENCY_NAMES = {
    'рублевые позиции': 'RUB', 'rub': 'RUB',
    'долларовые позиции': 'USD', 'usd': 'USD',
    'позиции в евро': 'EUR', 'eur': 'EUR',
}
PERIOD_REPLY = re.compile(rf'(?:за )?(?P<period>{MONTH}|{YEAR})(?: и (?P<second>{MONTH})| года?)?')
FILTER_REPLY = re.compile(r'(?:оставь(?:те)? )?только (?P<currency>.+)')
INLINE_FILTER = re.compile(r'(?P<question>.+?)(?:,\s*|\s+)только (?P<currency>.+)')
RESTRICTED_ACTION = re.compile(
    r'\b(?:удали\w*|измени\w*|обнови\w*|перезапиши\w*|выполни\w*|запусти\w*|'
    r'insert|delete|update|drop|alter|attach|pragma|python|shell)\b'
)


class RequestIssue(Exception):
    def __init__(self, status: str, message: str, draft: Plan | None = None):
        super().__init__(message)
        self.status = status
        self.draft = draft


def normalize_question(question: str) -> str:
    return ' '.join(question.lower().replace('ё', 'е').split()).rstrip(' .?!')


def interpret(question: str, pending: Plan | None, previous: Plan | None) -> Plan:
    normalized = normalize_question(question)
    if RESTRICTED_ACTION.search(normalized):
        raise RequestIssue('refused', 'Доступны только отчеты на чтение. Изменение данных и запуск кода запрещены.')

    currency_reply = FILTER_REPLY.fullmatch(normalized)
    if currency_reply:
        currency = CURRENCY_NAMES.get(currency_reply['currency'])
        base_plan = pending or previous
        if not base_plan or not currency:
            raise RequestIssue('clarification', 'Укажите отчет и валюту фильтра (RUB, USD или EUR).')
        return replace(base_plan, currency=currency)

    period_reply = PERIOD_REPLY.fullmatch(normalized)
    if pending and period_reply:
        periods = tuple(period for period in period_reply.groups() if period)
        if (pending.scenario == 'comparison' and len(pending.periods) == len(periods) == 1
                and re.fullmatch(MONTH, pending.periods[0])):
            if re.fullmatch(MONTH, periods[0]):
                periods = tuple(dict.fromkeys((*pending.periods, *periods)))
            else:
                periods = pending.periods
        return replace(pending, periods=periods)

    if pending and normalized in METRIC_NAMES:
        return replace(pending, metric=METRIC_NAMES[normalized])

    inline_filter = INLINE_FILTER.fullmatch(normalized)
    requested_currency = None
    if inline_filter:
        requested_currency = CURRENCY_NAMES.get(inline_filter['currency'])
        normalized = inline_filter['question']

    for scenario, pattern in QUESTIONS.items():
        match = pattern.fullmatch(normalized)
        if match:
            parts = match.groupdict()
            metric = METRIC_NAMES.get(parts['metric'])
            if parts['metric'] and not metric:
                raise RequestIssue('refused', 'Метрика отсутствует в словаре. Доступны активы и пассивы.')
            periods = tuple(period for key in ('period', 'second') if (period := parts.get(key)))
            draft = Plan(scenario, metric, periods, requested_currency)
            if inline_filter and requested_currency is None:
                raise RequestIssue('clarification', 'Укажите валюту фильтра (RUB, USD или EUR).', draft)
            return draft

    raise RequestIssue('clarification', 'Какой отчет нужен: сравнение, динамика или структура по валютам? Укажите метрику и период.')


def missing_detail(plan: Plan) -> str | None:
    if not plan.metric:
        return 'Какую метрику использовать: активы или пассивы?'
    if plan.scenario == 'comparison' and (
        len(set(plan.periods)) != 2 or not all(re.fullmatch(MONTH, period) for period in plan.periods)
    ):
        return 'Какие два разных месяца сравнить? Укажите периоды в формате YYYY-MM и YYYY-MM.'
    if plan.scenario == 'trend' and (len(plan.periods) != 1 or not re.fullmatch(YEAR, plan.periods[0])):
        return 'За какой год показать динамику по месяцам? Укажите год в формате YYYY.'
    if plan.scenario == 'structure' and (len(plan.periods) != 1 or not re.fullmatch(MONTH, plan.periods[0])):
        return 'За какой месяц показать структуру? Укажите месяц в формате YYYY-MM.'
    return None


class AgentSession:
    def __init__(self, database: Path):
        self.database = database
        self.pending: Plan | None = None
        self.previous: Plan | None = None

    def ask(self, question: str) -> dict:
        started = perf_counter()
        trace = {'source': self.database.name, 'planner': 'rules', 'steps': ['interpret_request']}
        try:
            report = self._report(question, trace)
        except RequestIssue as issue:
            if issue.status == 'refused':
                self.pending = None
            elif issue.draft is not None:
                self.pending = issue.draft
            report = {'status': issue.status, 'message': str(issue)}
        trace['elapsed_ms'] = round((perf_counter() - started) * 1000, 2)
        return {**report, 'trace': trace}

    def _report(self, question: str, trace: dict) -> dict:
        plan = interpret(question, self.pending, self.previous)
        trace['plan'] = asdict(plan)
        trace['steps'].append('validate_plan')
        detail = missing_detail(plan)
        if detail:
            self.pending = plan
            raise RequestIssue('clarification', detail)

        self.pending = None
        sql = QUERY_TEMPLATES[plan.scenario].strip()
        parameters = (plan.metric, *plan.periods, plan.currency, plan.currency)
        trace.update(tool='read_balances', formula=FORMULA, sql=sql, parameters=parameters)
        trace['steps'].append('read_balances')
        try:
            rows = read_balances(self.database, sql, parameters)
        except DataQualityError as error:
            raise RequestIssue('refused', f'{error} Проверьте набор и повторите запрос.') from error
        except sqlite3.Error as error:
            raise RequestIssue('refused', 'Не удалось прочитать таблицу балансов. Проверьте файл учебной базы.') from error

        trace['steps'].append('validate_result')
        if not rows or (plan.scenario == 'comparison' and len(rows) != 2):
            self.pending = plan
            raise RequestIssue('no_data', 'Нет полного результата за указанный период. Уточните период запроса.')

        self.previous = plan
        return {
            'status': 'ok',
            'report': {
                'scenario': plan.scenario,
                'metric': METRICS[plan.metric],
                'unit': UNIT,
                'periods': plan.periods,
                'currency': plan.currency,
                'rows': rows,
            },
        }
