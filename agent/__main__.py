"""Run the DeepSeek agent against the built-in synthetic balance data."""

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from lobach_case.data import seed_database

from .contracts import AgentRequest, AgentResponse
from .demo import DEMO_DATASET, DemoConversationStore, DemoDataGateway
from .llm import DeepSeekAdapter
from .service import BankDataAgent


CHECK_QUESTION = 'Сравни активы за 2026-01 и 2026-06'
CHECK_ROWS = ({'label': '2026-01', 'value': 2000}, {'label': '2026-06', 'value': 2750})


def _check(response: AgentResponse) -> int:
    if response.status != 'ok':
        print('Проверочный запрос не завершился расчётом. Подробности в ответе.', file=sys.stderr)
        return 1
    trace = response.trace
    if (response.report.scenario != 'comparison' or response.report.unit != 'млн ₽'
            or response.report.rows != CHECK_ROWS or trace.query is None):
        print('Результат расчёта отличается от эталона учебного набора.', file=sys.stderr)
        return 1
    if trace.llm.calls != 1 or trace.llm.input_tokens is None or trace.llm.output_tokens is None:
        print('В трассировке отсутствует статистика одного вызова DeepSeek.', file=sys.stderr)
        return 1
    print('Проверка DeepSeek пройдена.', file=sys.stderr)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description='Дата-агент DeepSeek на синтетических балансах')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('question', nargs='?', help='Вопрос. Без аргумента открывается диалог.')
    mode.add_argument('--check', action='store_true', help='Сверить один реальный запрос DeepSeek с эталоном.')
    arguments = parser.parse_args()
    if arguments.check and not os.getenv('DEEPSEEK_API_KEY', '').strip():
        print('Для проверки задайте DEEPSEEK_API_KEY в окружении.', file=sys.stderr)
        return 1

    with TemporaryDirectory(prefix='lobach-agent-') as directory:
        path = Path(directory) / 'demo.sqlite3'
        seed_database(path)
        user_id = 'local-demo'
        agent = BankDataAgent(
            DeepSeekAdapter(), DemoDataGateway(path, owner=user_id), DemoConversationStore(),
        )
        conversation = uuid4().hex

        def ask(question: str) -> AgentResponse:
            response = agent.ask(AgentRequest(conversation, uuid4().hex, DEMO_DATASET.id, question), user_id=user_id)
            print(json.dumps(asdict(response), ensure_ascii=False, indent=2, allow_nan=False))
            return response

        if arguments.check:
            return _check(ask(CHECK_QUESTION))
        if arguments.question is not None:
            return int(ask(arguments.question).status == 'error')
        while True:
            try:
                question = input('Вопрос (выход — /exit)> ').strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            if question == '/exit':
                return 0
            if question:
                ask(question)


if __name__ == '__main__':
    raise SystemExit(main())
