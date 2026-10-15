"""Tool contract: what every tool looks like to the ToolRegistry."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel


class ToolError(Exception):
    """Permanent failure: retrying will not help."""

    error_type = "tool_error"


class TransientToolError(ToolError):
    """Temporary failure (outage, rate limit, 5xx): the registry retries it with backoff."""

    error_type = "transient"


class ToolTimeoutError(TransientToolError):
    error_type = "timeout"


class NotFoundError(ToolError):
    """The requested record does not exist (unknown client, missing CRM record)."""

    error_type = "not_found"


class DataValidationError(ToolError):
    """Input or upstream data failed validation (malformed JSON, schema mismatch)."""

    error_type = "validation"


class ToolResult(BaseModel):
    """What agents get back from every tool call. Failures are values, never exceptions."""

    tool: str
    ok: bool
    data: Any = None
    error: str | None = None
    error_type: str | None = None
    latency_ms: float = 0.0
    attempts: int = 0
    cached: bool = False


class Tool(ABC):
    """A capability agents can use by name. Implementations return plain data or raise a
    ToolError; timing, retries, timeouts and error-to-result conversion live in the registry,
    so each tool stays a few lines of domain logic."""

    name: str
    description: str
    timeout_s: float = 5.0

    @abstractmethod
    def execute(self, **kwargs: Any) -> Any:
        """Do the work. Raise TransientToolError for retryable failures, ToolError otherwise."""
