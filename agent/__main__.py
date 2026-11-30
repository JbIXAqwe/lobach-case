"""Run the DeepSeek agent against the built-in synthetic balance data."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from lobach_case.data import seed_database

from .contracts import AgentRequest
from .demo import DEMO_DATASET, DemoConversationStore, DemoDataGateway
from .llm import DeepSeekAdapter
from .service import BankDataAgent


def main() -> int:
    parser = argparse.ArgumentParser(description='Дата-агент DeepSeek на синтетических балансах')
    parser.add_argument('question', nargs='?', help='Вопрос. Без аргумента открывается диалог.')
    arguments = parser.parse_args()

    with TemporaryDirectory(prefix='lobach-agent-') as directory:
        path = Path(directory) / 'demo.sqlite3'
        seed_database(path)
        user_id = 'local-demo'
        agent = BankDataAgent(
            DeepSeekAdapter(), DemoDataGateway(path, owner=user_id), DemoConversationStore(),
        )
        conversation = uuid4().hex

        def ask(question: str) -> str:
            response = agent.ask(AgentRequest(conversation, uuid4().hex, DEMO_DATASET.id, question), user_id=user_id)
            print(json.dumps(asdict(response), ensure_ascii=False, indent=2, allow_nan=False))
            return response.status

        if arguments.question is not None:
            return int(ask(arguments.question) == 'error')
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
