import argparse
import json
import sqlite3
from pathlib import Path

from .agent import AgentSession
from .data import seed_database


def print_response(response: dict) -> None:
    print(json.dumps(response, ensure_ascii=False, indent=2))


def main() -> int:
    parser = argparse.ArgumentParser(description='Аналитика синтетических банковских балансов')
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('seed', 'ask', 'chat'):
        subparser = commands.add_parser(command)
        subparser.add_argument('--db', type=Path, default=Path('demo.sqlite3'))
        if command == 'ask':
            subparser.add_argument('question')
    arguments = parser.parse_args()

    if arguments.command == 'seed':
        try:
            seed_database(arguments.db)
        except (OSError, sqlite3.Error) as error:
            parser.exit(1, f'Не удалось создать учебную базу ({type(error).__name__}).\n')
        print(f'Учебная база создана: {arguments.db}')
        return 0

    session = AgentSession(arguments.db)
    if arguments.command == 'ask':
        print_response(session.ask(arguments.question))
        return 0

    while True:
        try:
            question = input('Вопрос (выход — /exit)> ')
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if question.strip() == '/exit':
            return 0
        if question.strip():
            print_response(session.ask(question))


if __name__ == '__main__':
    raise SystemExit(main())
