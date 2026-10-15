"""Short-term memory: state that lives for exactly one run, shared through TaskContext."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any


class SessionMemory:
    """Per-run scratchpad: intermediate step results (key/value), an ordered event timeline,
    and a tool-result cache so the same call is not repeated within one run."""

    def __init__(self) -> None:
        self._values: dict[str, Any] = {}
        self._cache: dict[str, Any] = {}
        self.timeline: list[dict[str, Any]] = []

    def set(self, key: str, value: Any) -> None:
        self._values[key] = value

    def get(self, key: str, default: Any = None) -> Any:
        return self._values.get(key, default)

    def record(self, event: str, **details: Any) -> None:
        self.timeline.append(
            {"at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "event": event, **details}
        )

    @staticmethod
    def cache_key(tool: str, kwargs: dict[str, Any]) -> str:
        return f"{tool}:{json.dumps(kwargs, sort_keys=True, default=str)}"

    def cached(self, key: str) -> Any:
        return self._cache.get(key)

    def cache(self, key: str, value: Any) -> None:
        self._cache[key] = value
