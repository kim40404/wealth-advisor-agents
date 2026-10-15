"""ToolRegistry: the only way agents reach tools.

Agents call `registry.call("crm", client_id=...)` and always get a ToolResult back. Every call is
wrapped with a timeout, retry with exponential backoff for transient errors, a run-scoped circuit
breaker, latency measurement and structured logging.
"""
from __future__ import annotations

import contextvars
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from typing import Any

from ..logging_setup import get_logger, log_event
from ..utils.retry import CircuitBreaker, retry_call
from .base import Tool, ToolError, ToolResult, ToolTimeoutError, TransientToolError

# Failures that say something about the tool's health. A missing record or invalid input does not.
_HEALTH_FAILURES = frozenset({"transient", "timeout", "unexpected"})


class ToolRegistry:
    def __init__(
        self,
        *,
        max_attempts: int = 3,
        base_delay_s: float = 0.2,
        breaker_threshold: int = 2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._tools: dict[str, Tool] = {}
        self._max_attempts = max_attempts
        self._base_delay_s = base_delay_s
        self._sleep = sleep
        self._breaker = CircuitBreaker(breaker_threshold)
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tool")
        self._log = get_logger("tools")

    def register(self, tool: Tool, *, replace: bool = False) -> None:
        if tool.name in self._tools and not replace:
            raise ValueError(f"tool '{tool.name}' is already registered")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        return self._tools[name]

    def names(self) -> list[str]:
        return sorted(self._tools)

    def call(self, name: str, **kwargs: Any) -> ToolResult:
        start = time.perf_counter()
        tool = self._tools.get(name)
        if tool is None:
            return self._failure(name, start, 0, "unknown_tool", f"no tool registered under '{name}'")
        if self._breaker.is_open(name):
            return self._failure(
                name, start, 0, "circuit_open",
                f"skipped: circuit open after {self._breaker.threshold} consecutive failed calls in this run",
            )

        attempts = 0

        def attempt() -> Any:
            nonlocal attempts
            attempts += 1
            log_event(self._log, "tool_call", f"calling {name} (attempt {attempts})", level=logging.DEBUG,
                      tool=name, attempt=attempts, args=sorted(kwargs))
            return self._run_with_timeout(tool, kwargs)

        def on_retry(attempt_no: int, exc: Exception, delay: float) -> None:
            log_event(self._log, "tool_retry", f"{name} attempt {attempt_no} failed ({exc}); retrying in {delay:.2f}s",
                      level=logging.WARNING, tool=name, attempt=attempt_no, error=str(exc), delay_s=round(delay, 3))

        try:
            data = retry_call(
                attempt,
                max_attempts=self._max_attempts,
                should_retry=lambda exc: isinstance(exc, TransientToolError),
                base_delay_s=self._base_delay_s,
                sleep=self._sleep,
                on_retry=on_retry,
            )
        except ToolError as exc:
            return self._failure(name, start, attempts, exc.error_type, str(exc))
        except Exception as exc:  # a bug inside a tool must not crash the calling agent
            log_event(self._log, "error", f"{name} raised an unexpected {type(exc).__name__}",
                      level=logging.ERROR, exc_info=True, tool=name)
            return self._failure(name, start, attempts, "unexpected", f"{type(exc).__name__}: {exc}")

        self._breaker.record_success(name)
        latency = _ms_since(start)
        log_event(self._log, "tool_call", f"{name} ok after {attempts} attempt(s)",
                  tool=name, ok=True, attempts=attempts, duration_ms=latency)
        return ToolResult(tool=name, ok=True, data=data, latency_ms=latency, attempts=attempts)

    def _run_with_timeout(self, tool: Tool, kwargs: dict[str, Any]) -> Any:
        # copy_context() keeps run_id/agent/step on log lines emitted inside the worker thread.
        future = self._executor.submit(contextvars.copy_context().run, tool.execute, **kwargs)
        try:
            return future.result(timeout=tool.timeout_s)
        except FuturesTimeout:
            # ponytail: the worker thread cannot be killed and finishes in the background;
            # fine for I/O-bound tools, use process isolation for CPU-heavy ones.
            raise ToolTimeoutError(f"{tool.name} timed out after {tool.timeout_s:g}s") from None

    def _failure(self, name: str, start: float, attempts: int, error_type: str, error: str) -> ToolResult:
        latency = _ms_since(start)
        if error_type in _HEALTH_FAILURES and self._breaker.record_failure(name):
            log_event(self._log, "circuit_open",
                      f"circuit opened for {name} after {self._breaker.threshold} consecutive failed calls; "
                      "it will be skipped for the rest of this run", level=logging.WARNING, tool=name)
        event = "tool_skipped" if error_type == "circuit_open" else "tool_failed"
        log_event(self._log, event, f"{name} failed: {error}", level=logging.WARNING,
                  tool=name, error_type=error_type, attempts=attempts, duration_ms=latency)
        return ToolResult(tool=name, ok=False, error=error, error_type=error_type, latency_ms=latency, attempts=attempts)


def _ms_since(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)
