"""Agent abstraction: every agent receives a ToolRegistry and a TaskContext and returns an AgentResult."""
from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from ..logging_setup import get_logger, log_event
from ..memory.short_term import SessionMemory
from ..models import AgentResult, TaskContext
from ..tools.base import ToolResult
from ..tools.registry import ToolRegistry


class BaseAgent(ABC):
    """Base class for all agents.

    Agents reach tools only through the injected ToolRegistry, by name. They never import or
    construct concrete tool classes, so a tool can be swapped (mock CRM -> real CRM, Groq ->
    another LLM) without touching agent code. `run()` is the public entry point and never raises;
    subclasses implement `handle()`.
    """

    name: str

    def __init__(self, tools: ToolRegistry) -> None:
        self.tools = tools
        self.log = get_logger(f"agent.{self.name}")

    def run(self, context: TaskContext) -> AgentResult:
        return run_safely(self.name, self.handle, context, self.log)

    @abstractmethod
    def handle(self, context: TaskContext) -> AgentResult: ...

    def call_tool(self, context: TaskContext, tool: str, *, cache: bool = False, **kwargs: Any) -> ToolResult:
        """Call a tool by name. With cache=True a successful result is reused for the rest of the run."""
        key = SessionMemory.cache_key(tool, kwargs)
        if cache and (hit := context.session.cached(key)) is not None:
            log_event(self.log, "cache_hit", f"{tool} served from session cache", tool=tool)
            return hit.model_copy(update={"cached": True})
        result = self.tools.call(tool, **kwargs)
        if cache and result.ok:
            context.session.cache(key, result)
        return result


def run_safely(
    name: str, fn: Callable[[TaskContext], AgentResult], context: TaskContext, log: logging.Logger
) -> AgentResult:
    """Run a step, time it, and turn any unexpected exception into a failed AgentResult."""
    start = time.perf_counter()
    try:
        result = fn(context)
    except Exception as exc:
        log_event(log, "error", f"{name} crashed: {type(exc).__name__}: {exc}", level=logging.ERROR, exc_info=True)
        result = AgentResult(agent=name, status="failed", errors=[f"unexpected error in {name}: {type(exc).__name__}: {exc}"])
    result.duration_ms = round((time.perf_counter() - start) * 1000, 1)
    return result
