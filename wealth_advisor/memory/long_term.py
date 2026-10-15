"""Long-term memory: per-client history that survives across runs."""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from pathlib import Path

from ..logging_setup import get_logger, log_event
from ..models import ClientHistory

_log = get_logger("memory")


class LongTermMemory(ABC):
    """Storage port. JSONFileMemory today; a SQLite/Postgres or vector-store adapter implements
    the same two methods and nothing else in the system changes."""

    @abstractmethod
    def load(self, client_id: str) -> ClientHistory: ...

    @abstractmethod
    def save(self, history: ClientHistory) -> None: ...


class JSONFileMemory(LongTermMemory):
    """One JSON file per client: <directory>/<client_id>.json, written atomically."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)

    def path_for(self, client_id: str) -> Path:
        return self.directory / f"{client_id}.json"

    def load(self, client_id: str) -> ClientHistory:
        path = self.path_for(client_id)
        if not path.exists():
            return ClientHistory(client_id=client_id)
        try:
            return ClientHistory.model_validate_json(path.read_text(encoding="utf-8"))
        except ValueError as exc:  # corrupt or schema-incompatible file
            # Never let a bad memory file take the run down: keep it for inspection, start fresh.
            backup = path.with_name(f"{client_id}.corrupt.json")
            path.replace(backup)
            log_event(_log, "error", f"memory file for {client_id} was unreadable ({type(exc).__name__}); "
                      f"moved to {backup.name} and starting a fresh history", level=logging.WARNING)
            return ClientHistory(client_id=client_id)

    def save(self, history: ClientHistory) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.path_for(history.client_id)
        tmp = path.with_name(f"{path.name}.tmp")
        tmp.write_text(history.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(path)  # atomic rename on POSIX and Windows
