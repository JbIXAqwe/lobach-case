
from pathlib import Path
from tempfile import TemporaryDirectory

from lobach_case.agent import AgentSession
from lobach_case.data import seed_database
from lobach_case.reports import save_report


QUESTIONS = {
    "comparison": (
        "Сравни активы за 2026-01 и 2026-06"
    ),
    "trend": (
        "Покажи динамику активов по месяцам за 2026"
    ),
    "structure": (
        "Покажи структуру активов по валютам за 2026-06"
    ),
}


def main():
    output_dir = Path("reports")

    with TemporaryDirectory() as temp_dir:
        database = Path(temp_dir) / "demo.sqlite3"

        seed_database(database)
        agent = AgentSession(database)

        for name, question in QUESTIONS.items():
            result = agent.ask(question)

            if result["status"] != "ok":
                raise RuntimeError(
                    result.get("message", "Ошибка агента")
                )

            path = save_report(
                result,
                output_dir / f"{name}.html",
            )

            print(f"Отчёт сохранён: {path}")


if __name__ == "__main__":
    main()
