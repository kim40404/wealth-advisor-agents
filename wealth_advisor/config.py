"""Settings from environment variables (.env supported) with sane defaults."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"

load_dotenv(PROJECT_ROOT / ".env")  # silently skipped when there is no .env


@dataclass(frozen=True)
class AnomalyThresholds:
    """Every detection threshold in one place. Demo values; the README explains each one."""

    zscore: float = 3.0
    zscore_min_samples: int = 8
    iqr_multiplier: float = 3.0
    iqr_min_samples: int = 12
    large_txn_income_pct: float = 50.0
    new_counterparty_min_amount: float = 2_000.0
    baseline_days: int = 30
    velocity_count: int = 4
    velocity_window_minutes: int = 60
    unusual_hour_start: int = 0
    unusual_hour_end: int = 5
    unusual_hour_min_amount: float = 100.0
    duplicate_window_minutes: int = 10
    spending_trend_pct: float = 30.0
    min_cash_buffer_months: float = 3.0
    concentration_pct: float = 40.0
    max_risky_allocation_pct: dict[str, float] = field(
        default_factory=lambda: {"conservative": 60.0, "moderate": 80.0}
    )
    drawdown_pct: float = 20.0
    # Demo list modelled on the FATF "call for action" jurisdictions.
    high_risk_countries: frozenset[str] = frozenset({"KP", "IR", "MM"})


@dataclass(frozen=True)
class Settings:
    clients_dir: Path = DATA_DIR / "clients"
    crm_records_path: Path = DATA_DIR / "crm" / "crm_records.json"
    benchmarks_path: Path = DATA_DIR / "market" / "benchmarks.json"
    memory_dir: Path = DATA_DIR / "memory"
    log_dir: Path = PROJECT_ROOT / "logs"
    output_dir: Path = PROJECT_ROOT / "samples" / "output"
    log_level: str = "INFO"

    groq_api_key: str | None = None
    groq_model: str = "llama-3.3-70b-versatile"

    # Tool registry behaviour
    tool_max_attempts: int = 3
    tool_retry_base_delay_s: float = 0.2
    circuit_breaker_threshold: int = 2  # consecutive failed calls (each already retried)
    crm_timeout_s: float = 2.0

    # Human-in-the-loop: pause when the risk score reaches this (or any high/critical anomaly)
    review_risk_threshold: int = 60

    # Mock CRM failure simulation (--simulate-failures)
    crm_failure_rate: float = 0.0
    crm_timeout: bool = False
    crm_missing: bool = False
    crm_latency_ms: int = 0
    crm_seed: int | None = 42

    thresholds: AnomalyThresholds = field(default_factory=AnomalyThresholds)

    @classmethod
    def from_env(cls, **overrides: object) -> Settings:
        env = {
            "log_level": os.getenv("LOG_LEVEL", "INFO").upper(),
            "groq_api_key": os.getenv("GROQ_API_KEY") or None,
            "groq_model": os.getenv("GROQ_MODEL") or "llama-3.3-70b-versatile",
        }
        return cls(**{**env, **overrides})
