"""CRMTool: client profile lookup behind a CRMClient interface (mock implementation included)."""
from __future__ import annotations

import json
import random
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ..models import CRMProfile
from .base import DataValidationError, NotFoundError, Tool, TransientToolError


class CRMClient(ABC):
    """Port for the CRM system. A Salesforce/HubSpot HTTP adapter would implement this one method."""

    @abstractmethod
    def fetch_profile(self, client_id: str) -> dict[str, Any] | None:
        """Return the raw CRM record, None if the client is unknown. Raise TransientToolError on outages."""


class MockCRMClient(CRMClient):
    """Reads data/crm/crm_records.json and can simulate the ways a real CRM API fails."""

    def __init__(
        self,
        records_path: Path,
        *,
        failure_rate: float = 0.0,
        simulate_timeout: bool = False,
        simulate_missing: bool = False,
        latency_ms: int = 0,
        hang_s: float = 3.0,
        seed: int | None = None,
    ) -> None:
        self._records: dict[str, Any] = json.loads(Path(records_path).read_text(encoding="utf-8"))
        self.failure_rate = failure_rate
        self.simulate_timeout = simulate_timeout
        self.simulate_missing = simulate_missing
        self.latency_ms = latency_ms
        self.hang_s = hang_s
        self._rng = random.Random(seed)
        self.calls = 0

    def fetch_profile(self, client_id: str) -> dict[str, Any] | None:
        self.calls += 1
        if self.latency_ms:
            time.sleep(self.latency_ms / 1000)
        if self.simulate_timeout:
            time.sleep(self.hang_s)  # longer than the tool timeout, so the registry's timeout fires
        if self._rng.random() < self.failure_rate:
            raise TransientToolError("CRM API returned 503 Service Unavailable (simulated)")
        if self.simulate_missing:
            return None
        return self._records.get(client_id)


class CRMTool(Tool):
    name = "crm"
    description = "Fetch a client's CRM profile: risk tolerance, goals, horizon, KYC, relationship manager."

    def __init__(self, client: CRMClient, *, timeout_s: float = 2.0) -> None:
        self._client = client
        self.timeout_s = timeout_s

    def execute(self, *, client_id: str) -> CRMProfile:
        record = self._client.fetch_profile(client_id)
        if record is None:
            raise NotFoundError(f"no CRM record for client '{client_id}'")
        try:
            return CRMProfile.model_validate({**record, "client_id": client_id, "source": "crm"})
        except ValidationError as exc:
            raise DataValidationError(f"CRM record failed validation ({exc.error_count()} error(s))") from None
