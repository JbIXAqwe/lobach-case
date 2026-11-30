
from pathlib import Path
from tempfile import TemporaryDirectory

from agent.contracts import AgentRequest, ReportResponse
from agent.demo import DEMO_DATASET, DemoConversationStore, DemoDataGateway
from agent.service import BankDataAgent
from lobach_case.data import seed_database
from lobach_case.local_planner import LocalPlanner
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


def demo_reports() -> dict[str, ReportResponse]:
    """Calculate the three demo reports through the same core used by the web chat."""
    reports = {}
    with TemporaryDirectory() as temp_dir:
        database = Path(temp_dir) / "demo.sqlite3"

        seed_database(database)
        user_id = 'report-demo'
        agent = BankDataAgent(LocalPlanner(), DemoDataGateway(database, owner=user_id), DemoConversationStore())

        for name, question in QUESTIONS.items():
            result = agent.ask(AgentRequest(name, name, DEMO_DATASET.id, question), user_id=user_id)

            if result.status != "ok":
                raise RuntimeError(result.message)
            reports[name] = result
    return reports


def main(output_dir: Path = Path("reports")) -> None:
    for name, result in demo_reports().items():
        path = save_report(result, output_dir / f"{name}.html")
        print(f"Отчёт сохранён: {path}")


if __name__ == "__main__":
    main()
