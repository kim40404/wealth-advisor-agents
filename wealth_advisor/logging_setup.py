"""Structured logging: readable console lines plus one JSON-lines file per run.

Every record carries run_id, client_id, agent, step and event. The first four come from context
variables set by the orchestrator, so a tool call logged deep inside the registry is still
attributed to the agent and step that triggered it.
"""
from __future__ import annotations

import contextvars
import json
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_LOGGER = "wealth_advisor"
_CONTEXT_FIELDS = ("run_id", "client_id", "agent", "step")
_context = {name: contextvars.ContextVar(f"log_{name}", default="-") for name in _CONTEXT_FIELDS}

logging.getLogger(ROOT_LOGGER).setLevel(logging.DEBUG)  # handlers decide what is shown


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"{ROOT_LOGGER}.{name}")


@contextmanager
def log_context(**values: str) -> Iterator[None]:
    """Attach run_id/client_id/agent/step to every record logged inside the block."""
    tokens = [(_context[key], _context[key].set(value)) for key, value in values.items()]
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


def log_event(
    logger: logging.Logger,
    event: str,
    message: str,
    *,
    level: int = logging.INFO,
    exc_info: bool = False,
    **fields: Any,
) -> None:
    logger.log(level, message, exc_info=exc_info, extra={"event": event, "fields": fields})


class _ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        for name in _CONTEXT_FIELDS:
            setattr(record, name, _context[name].get())
        record.__dict__.setdefault("event", "log")
        record.__dict__.setdefault("fields", {})
        return True


class JsonLinesFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            **{name: getattr(record, name) for name in _CONTEXT_FIELDS},
            "event": record.event,
            "message": record.getMessage(),
        }
        for key, value in record.fields.items():
            entry.setdefault(key, value)
        if record.exc_info:
            entry["traceback"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str, ensure_ascii=False)


class ConsoleFormatter(logging.Formatter):
    """One readable line per record. Tracebacks go to the JSONL file only."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created).strftime("%H:%M:%S")
        where = record.agent if record.step in ("-", record.agent) else f"{record.agent}:{record.step}"
        duration = record.fields.get("duration_ms")
        suffix = f" ({duration:.0f} ms)" if isinstance(duration, (int, float)) else ""
        return f"{ts} {record.levelname:<7} [{where}] {record.event}: {record.getMessage()}{suffix}"


def setup_logging(level: str = "INFO") -> None:
    """Install the console handler (idempotent). Called once by the CLI."""
    logger = logging.getLogger(ROOT_LOGGER)
    if any(getattr(h, "_wealth_console", False) for h in logger.handlers):
        return
    handler = logging.StreamHandler(sys.stderr)
    handler._wealth_console = True  # type: ignore[attr-defined]
    handler.setLevel(level)
    handler.setFormatter(ConsoleFormatter())
    handler.addFilter(_ContextFilter())
    logger.addHandler(handler)
    logger.propagate = False


@contextmanager
def run_log_file(log_dir: Path, run_id: str) -> Iterator[Path]:
    """Write every record of one run (DEBUG and up) to logs/run_<run_id>.jsonl."""
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"run_{run_id}.jsonl"
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(JsonLinesFormatter())
    handler.addFilter(_ContextFilter())
    logger = logging.getLogger(ROOT_LOGGER)
    logger.addHandler(handler)
    try:
        yield path
    finally:
        logger.removeHandler(handler)
        handler.close()
