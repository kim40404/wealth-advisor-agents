"""ClientDataTool: loads raw client JSON from data/clients/."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .base import DataValidationError, NotFoundError, Tool, TransientToolError

CLIENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


class ClientDataTool(Tool):
    name = "client_data"
    description = "Load a client's raw financial data (profile, transactions, holdings) from the JSON store."

    def __init__(self, clients_dir: Path) -> None:
        self.clients_dir = Path(clients_dir)

    def execute(self, *, client_id: str) -> dict[str, Any]:
        # Trust boundary: the id ends up in a filesystem glob, so reject anything path-like.
        if not CLIENT_ID_PATTERN.match(client_id or ""):
            raise DataValidationError(f"invalid client id {client_id!r}")
        path = self._find(client_id)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise DataValidationError(f"{path.name} is not valid JSON (line {exc.lineno}: {exc.msg})") from None
        except OSError as exc:
            raise TransientToolError(f"could not read {path.name}: {exc.strerror}") from None
        if not isinstance(raw, dict):
            raise DataValidationError(f"{path.name} must contain a JSON object at the top level")
        return raw

    def list_client_ids(self) -> list[str]:
        return sorted({p.stem.split("_")[0] for p in self.clients_dir.glob("*.json")})

    def _find(self, client_id: str) -> Path:
        # Files are named <id>.json or <id>_<label>.json (e.g. C002_anomalies.json).
        candidates = sorted(self.clients_dir.glob(f"{client_id}.json")) + sorted(
            self.clients_dir.glob(f"{client_id}_*.json")
        )
        if not candidates:
            raise NotFoundError(f"no data file for client '{client_id}'")
        return candidates[0]
