"""MarketDataTool: benchmark returns, model portfolios and the risk-free rate."""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ..models import MarketBenchmarks
from .base import DataValidationError, NotFoundError, Tool


class MarketDataProvider(ABC):
    """Port for market data. A vendor API adapter (Bloomberg, Refinitiv, ...) would implement this."""

    @abstractmethod
    def load(self) -> dict[str, Any]: ...


class StaticMarketDataProvider(MarketDataProvider):
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> dict[str, Any]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise NotFoundError(f"benchmark file not found: {self.path.name}") from None
        except (OSError, json.JSONDecodeError) as exc:
            raise DataValidationError(f"benchmark file unreadable: {exc}") from None


class MarketDataTool(Tool):
    name = "market_data"
    description = "Benchmark returns, model portfolios per risk profile and the risk-free rate."

    def __init__(self, provider: MarketDataProvider) -> None:
        self._provider = provider

    def execute(self) -> MarketBenchmarks:
        try:
            return MarketBenchmarks.model_validate(self._provider.load())
        except ValidationError as exc:
            raise DataValidationError(f"benchmark data failed validation ({exc.error_count()} error(s))") from None
