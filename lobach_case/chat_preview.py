"""Temporary UI adapter for the rule-based prototype, not the AGENT-01 contract."""
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .agent import AgentSession
from .data import seed_database
from .xlsx_import import MAX_FILE_BYTES, import_xlsx


class PreviewChat:
    """Keep one independent prototype dialogue per dataset in a browser session."""

    def __init__(self):
        self._directory = TemporaryDirectory(prefix='lobach-preview-')
        self._root = Path(self._directory.name)
        self.datasets = {}
        self.messages = {}
        self._sessions = {}
        demo = self._root / 'demo.sqlite3'
        seed_database(demo)
        self._register('demo', 'Демонстрационные балансы', demo)

    def _register(self, key, name, path):
        self.datasets[key] = name
        self.messages[key] = []
        self._sessions[key] = AgentSession(path)

    def upload(self, name: str, content: bytes) -> dict:
        if not name.lower().endswith('.xlsx') or len(content) > MAX_FILE_BYTES:
            return {'status': 'error', 'issues': [{'message': 'Нужен XLSX размером до 20 МБ.'}]}
        key = uuid4().hex
        source = self._root / (key + '.xlsx')
        destination = self._root / (key + '.sqlite3')
        try:
            source.write_bytes(content)
            result = import_xlsx(source, destination, balances=True)
        finally:
            source.unlink(missing_ok=True)
        result.pop('database', None)  # Do not expose internal paths in the UI.
        if result['status'] == 'ok':
            self._register(key, name, destination)
            result['dataset_id'] = key
        return result

    def ask(self, dataset_id: str, question: str) -> dict:
        if dataset_id not in self._sessions:
            raise KeyError('Неизвестный набор данных.')
        question = question.strip()
        if not question:
            raise ValueError('Введите вопрос.')
        result = self._sessions[dataset_id].ask(question)
        self.messages[dataset_id].extend([('user', question), ('assistant', result)])
        return result

    def close(self):
        self._directory.cleanup()
