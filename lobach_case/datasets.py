"""Small dataset catalog used to verify QA-02 access boundaries."""

from dataclasses import dataclass
from pathlib import Path

from .data import seed_database


@dataclass(frozen=True)
class Dataset:
    dataset_id: str
    owner_id: str
    database: Path


class DatasetCatalog:
    def __init__(self) -> None:
        self._datasets: dict[str, Dataset] = {}

    def register(self, dataset_id: str, owner_id: str, database: Path) -> Dataset:
        if dataset_id in self._datasets:
            raise ValueError(f'Dataset already exists: {dataset_id}')
        dataset = Dataset(dataset_id, owner_id, database)
        self._datasets[dataset_id] = dataset
        return dataset

    def get_for_chat(self, dataset_id: str, user_id: str, chat_owner_id: str) -> Dataset:
        dataset = self._datasets.get(dataset_id)
        if dataset is None:
            raise KeyError(f'Unknown dataset: {dataset_id}')
        if dataset.owner_id != user_id or chat_owner_id != user_id:
            raise PermissionError('Набор недоступен текущему пользователю.')
        return dataset


def seed_secondary_database(path: Path) -> None:
    """Create a second independent demo dataset using the same schema."""
    seed_database(path)
