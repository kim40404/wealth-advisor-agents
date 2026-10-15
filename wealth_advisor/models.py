"""Domain models shared by agents, tools, memory and the orchestrator (pydantic v2)."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .memory.short_term import SessionMemory

Severity = Literal["low", "medium", "high", "critical"]
SEVERITY_RANK: dict[str, int] = {"low": 1, "medium": 2, "high": 3, "critical": 4}
RiskTolerance = Literal["conservative", "moderate", "aggressive", "unknown"]
StepStatus = Literal["success", "partial", "failed"]
Priority = Literal["low", "medium", "high", "urgent"]

KNOWN_CURRENCIES = frozenset(
    {"USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "SGD", "HKD", "CNY", "IDR", "AED", "INR"}
)
SPENDING_TYPES = frozenset({"card", "direct_debit", "atm", "fee"})


# --------------------------------------------------------------------------- client data
class Transaction(BaseModel):
    """One booked transaction. `amount` is always positive and in the client's base currency;
    `direction` gives the sign and `currency` is the original (instructed) currency."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    id: str = Field(min_length=1)
    timestamp: datetime
    amount: float = Field(gt=0, allow_inf_nan=False)
    direction: Literal["debit", "credit"]
    type: Literal["card", "direct_debit", "transfer", "deposit", "atm", "fee"]
    category: str = "uncategorized"
    counterparty: str | None = None
    currency: str
    country: str | None = None

    @field_validator("timestamp")
    @classmethod
    def _wall_clock(cls, value: datetime) -> datetime:
        # Rules such as "unusual hours" reason about the client's local wall-clock time.
        return value.replace(tzinfo=None)

    @field_validator("currency")
    @classmethod
    def _known_currency(cls, value: str) -> str:
        value = value.upper()
        if value not in KNOWN_CURRENCIES:
            raise ValueError(f"unknown currency '{value}'")
        return value

    @field_validator("category")
    @classmethod
    def _normalise_category(cls, value: str) -> str:
        return value.lower() or "uncategorized"

    @field_validator("country")
    @classmethod
    def _upper_country(cls, value: str | None) -> str | None:
        return value.upper() if value else None


class Holding(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    symbol: str = Field(min_length=1)
    name: str | None = None
    asset_class: Literal["equity", "bond", "cash", "crypto", "real_estate", "commodity", "fund"]
    diversified: bool = False  # ETFs / funds: exempt from single-position concentration
    quantity: float | None = Field(default=None, ge=0)
    market_value: float = Field(ge=0, allow_inf_nan=False)
    cost_basis: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    peak_value: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class Client(BaseModel):
    client_id: str
    name: str
    currency: str = "USD"
    monthly_income: float | None = Field(default=None, gt=0)
    transactions: list[Transaction] = []
    holdings: list[Holding] = []


class CRMProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    client_id: str
    risk_tolerance: RiskTolerance = "unknown"
    goals: list[str] = []
    investment_horizon_years: int | None = Field(default=None, ge=0)
    kyc_status: Literal["verified", "pending", "expired", "unknown"] = "unknown"
    relationship_manager: str | None = None
    last_contact_date: date | None = None
    source: Literal["crm", "default"] = "crm"

    @classmethod
    def default(cls, client_id: str) -> CRMProfile:
        return cls(client_id=client_id, source="default")


class ModelPortfolio(BaseModel):
    name: str
    allocation_pct: dict[str, float]
    return_1y_pct: float


class MarketBenchmarks(BaseModel):
    as_of: date
    risk_free_rate_pct: float
    indices: dict[str, dict[str, Any]] = {}
    model_portfolios: dict[str, ModelPortfolio]


# --------------------------------------------------------------------------- data quality
class RowIssue(BaseModel):
    section: Literal["client", "transactions", "holdings", "crm", "market"]
    index: int | None = None
    record_id: str | None = None
    reason: str


class DataQuality(BaseModel):
    transactions_received: int = 0
    transactions_valid: int = 0
    holdings_received: int = 0
    holdings_valid: int = 0
    crm_status: Literal["ok", "missing", "unavailable", "not_called"] = "not_called"
    market_status: Literal["ok", "unavailable", "not_called"] = "not_called"
    issues: list[RowIssue] = []


# --------------------------------------------------------------------------- analysis
class CashFlowMonth(BaseModel):
    month: str
    income: float
    spending: float
    invested: float
    other_outflows: float
    net: float
    spending_by_category: dict[str, float] = {}


class Metrics(BaseModel):
    currency: str
    total_portfolio_value: float = 0.0
    allocation_pct: dict[str, float] = {}
    top_holding: dict[str, Any] | None = None
    hhi: int = 0
    risky_asset_pct: float = 0.0
    cash_holdings: float = 0.0
    portfolio_return_pct: float | None = None
    benchmark: dict[str, Any] | None = None
    monthly_cash_flow: list[CashFlowMonth] = []
    avg_monthly_income: float = 0.0
    income_source: Literal["declared", "observed", "none"] = "none"
    avg_monthly_spending: float = 0.0
    savings_rate_pct: float | None = None
    spending_by_category: dict[str, float] = {}
    cash_buffer_months: float | None = None


class Anomaly(BaseModel):
    id: str  # stable fingerprint "<type>:<key>", so the same finding matches across runs
    type: str
    category: Literal["transaction", "portfolio", "cashflow"]
    severity: Severity
    evidence: dict[str, Any]
    explanation: str
    rule_or_method: str
    status: Literal["new", "recurring"] = "new"
    times_seen_before: int = 0
    previously_dismissed: bool = False
    dismissed: bool = False
    original_severity: Severity | None = None
    human_note: str | None = None

    @property
    def active(self) -> bool:
        """Counts toward the risk score and the human-review trigger."""
        return not (self.dismissed or self.previously_dismissed)


class RiskComponent(BaseModel):
    component: str
    points: int
    max_points: int
    reason: str


class Insight(BaseModel):
    """One advisory recommendation: an action backed by deterministic evidence."""

    id: str
    action: str
    rationale: str
    priority: Priority
    linked_anomalies: list[str] = []
    confidence: float = Field(ge=0, le=1)


class NarrativeRecommendation(BaseModel):
    id: str
    action: str = Field(min_length=5, max_length=600)
    rationale: str = Field(min_length=5, max_length=1200)


class AdvisoryNarrative(BaseModel):
    """What an LLM provider (or the rule-based fallback) must return. Validated before use."""

    summary: str = Field(min_length=20, max_length=4000)
    recommendations: list[NarrativeRecommendation]


# --------------------------------------------------------------------------- memory
class MemoryContext(BaseModel):
    """What this run was compared against in long-term memory."""

    previous_runs: int = 0
    last_run_at: datetime | None = None
    last_risk_score: int | None = None
    risk_score_change: int | None = None
    new_anomalies: list[str] = []
    recurring_anomalies: list[str] = []
    resolved_since_last_run: list[str] = []
    previously_dismissed: list[str] = []
    changes_summary: list[str] = []


class RunSummary(BaseModel):
    run_id: str
    run_at: datetime
    status: str
    risk_score: int | None
    confidence: float
    top_anomalies: list[str] = []
    anomaly_ids: list[str] = []
    recommendations: list[str] = []


class AnomalyRecord(BaseModel):
    type: str
    first_seen: datetime
    last_seen: datetime
    times_seen: int
    last_severity: Severity


class OverrideRecord(BaseModel):
    run_id: str
    decided_at: datetime | None
    reviewer: str | None
    mode: str | None
    action: str
    anomaly_id: str | None = None
    value: str | None = None
    note: str | None = None


class ClientHistory(BaseModel):
    """Long-term memory for one client: past run summaries, anomaly history, advisor overrides."""

    client_id: str
    runs: list[RunSummary] = []  # ponytail: unbounded; cap or move to a DB when histories get long
    anomaly_history: dict[str, AnomalyRecord] = {}
    overrides: list[OverrideRecord] = []

    def last_completed_run(self) -> RunSummary | None:
        return next((r for r in reversed(self.runs) if r.status in ("success", "partial")), None)

    def dismissed(self) -> dict[str, OverrideRecord]:
        return {o.anomaly_id: o for o in self.overrides if o.action == "dismiss" and o.anomaly_id}

    def severity_overrides(self) -> dict[str, OverrideRecord]:
        """Latest severity override per anomaly (later records win)."""
        return {o.anomaly_id: o for o in self.overrides if o.action == "override_severity" and o.anomaly_id}

    def record_run(self, summary: RunSummary, anomalies: list[Anomaly]) -> None:
        self.runs.append(summary)
        for anomaly in anomalies:
            record = self.anomaly_history.get(anomaly.id)
            if record:
                record.last_seen = summary.run_at
                record.times_seen += 1
                record.last_severity = anomaly.severity
            else:
                self.anomaly_history[anomaly.id] = AnomalyRecord(
                    type=anomaly.type,
                    first_seen=summary.run_at,
                    last_seen=summary.run_at,
                    times_seen=1,
                    last_severity=anomaly.severity,
                )

    def record_review(self, review: HumanReview, run_id: str) -> None:
        for decision in review.decisions:
            self.overrides.append(
                OverrideRecord(
                    run_id=run_id,
                    decided_at=review.decided_at,
                    reviewer=review.reviewer,
                    mode=review.mode,
                    **decision.model_dump(),
                )
            )


# --------------------------------------------------------------------------- human in the loop
DecisionAction = Literal["approve", "dismiss", "override_severity", "override_risk_tolerance", "abort"]
ReviewOutcome = Literal["not_required", "not_reached", "approved", "modified", "aborted"]


class HumanDecision(BaseModel):
    action: DecisionAction
    anomaly_id: str | None = None
    value: str | None = None  # new severity or risk tolerance
    note: str | None = None

    @model_validator(mode="after")
    def _check_arguments(self) -> HumanDecision:
        if self.action in ("dismiss", "override_severity") and not self.anomaly_id:
            raise ValueError(f"'{self.action}' needs an anomaly_id")
        if self.action == "override_severity" and self.value not in SEVERITY_RANK:
            raise ValueError("override_severity value must be low, medium, high or critical")
        if self.action == "override_risk_tolerance" and self.value not in ("conservative", "moderate", "aggressive"):
            raise ValueError("override_risk_tolerance value must be conservative, moderate or aggressive")
        return self


class ReviewRequest(BaseModel):
    client_id: str
    client_name: str
    risk_score: int
    risk_threshold: int
    risk_tolerance: str
    trigger_reasons: list[str]
    anomalies: list[Anomaly]


class HumanReview(BaseModel):
    required: bool
    outcome: ReviewOutcome
    trigger_reasons: list[str] = []
    mode: str | None = None
    reviewer: str | None = None
    decided_at: datetime | None = None
    decisions: list[HumanDecision] = []
    changes: list[str] = []

    @staticmethod
    def outcome_for(decisions: list[HumanDecision]) -> ReviewOutcome:
        actions = {d.action for d in decisions}
        if "abort" in actions:
            return "aborted"
        return "modified" if actions - {"approve"} else "approved"

    @classmethod
    def completed(
        cls, request: ReviewRequest, *, mode: str, reviewer: str, decisions: list[HumanDecision]
    ) -> HumanReview:
        return cls(
            required=True,
            outcome=cls.outcome_for(decisions),
            trigger_reasons=request.trigger_reasons,
            mode=mode,
            reviewer=reviewer,
            decided_at=datetime.now(timezone.utc),
            decisions=decisions,
        )


# --------------------------------------------------------------------------- orchestration
class AgentResult(BaseModel):
    agent: str
    status: StepStatus
    data: dict[str, Any] = {}
    warnings: list[str] = []
    errors: list[str] = []
    retryable: bool = False  # the orchestrator may retry the step
    duration_ms: float = 0.0


class TraceEntry(BaseModel):
    step: str
    agent: str
    status: Literal["success", "partial", "failed", "skipped"]
    duration_ms: float = 0.0
    attempts: int = 1
    note: str | None = None


class Degradation(BaseModel):
    source: str
    reason: str
    penalty: float


class TaskContext(BaseModel):
    """Everything one run shares between steps. Created by the orchestrator, passed to each agent."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    run_id: str
    client_id: str
    session: SessionMemory = Field(default_factory=SessionMemory)
    history: ClientHistory | None = None
    human_review: HumanReview | None = None
    degradations: list[Degradation] = []
    trace: list[TraceEntry] = []
    routing_decisions: list[str] = []
    abort_reason: str | None = None

    def store(self, step: str, result: AgentResult) -> None:
        self.session.set(f"result:{step}", result)

    def result(self, step: str) -> AgentResult | None:
        return self.session.get(f"result:{step}")

    def data(self, step: str) -> dict[str, Any]:
        result = self.result(step)
        return result.data if result else {}

    def degrade(self, source: str, reason: str, penalty: float) -> None:
        """Record something that lowers confidence in the report (idempotent per source+reason)."""
        if not any(d.source == source and d.reason == reason for d in self.degradations):
            self.degradations.append(Degradation(source=source, reason=reason, penalty=penalty))

    @property
    def confidence(self) -> float:
        return round(max(0.05, 1.0 - sum(d.penalty for d in self.degradations)), 2)


class AdvisoryReport(BaseModel):
    run_id: str
    generated_at: datetime
    client_id: str
    client: dict[str, Any] = {}
    status: Literal["success", "partial", "failed", "aborted"]
    confidence: float
    confidence_notes: list[str] = []
    summary: str = ""
    data_quality: DataQuality | None = None
    metrics: Metrics | None = None
    risk_score: int | None = None
    risk_breakdown: list[RiskComponent] = []
    anomalies: list[Anomaly] = []
    recommendations: list[Insight] = []
    human_review: HumanReview
    memory_context: MemoryContext | None = None
    execution_trace: list[TraceEntry] = []
    routing_decisions: list[str] = []
    llm_used: str = "none"
    errors: list[str] = []
    warnings: list[str] = []
    log_file: str | None = None
