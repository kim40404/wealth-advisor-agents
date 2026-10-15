"""AnalyzerAgent: portfolio and cash-flow metrics, anomaly detection, risk score, memory comparison."""
from __future__ import annotations

import logging
from collections import Counter, defaultdict

from ..logging_setup import log_event
from ..models import (
    SEVERITY_RANK,
    SPENDING_TYPES,
    AgentResult,
    Anomaly,
    CashFlowMonth,
    Client,
    ClientHistory,
    CRMProfile,
    HumanReview,
    MarketBenchmarks,
    MemoryContext,
    Metrics,
    OverrideRecord,
    RiskComponent,
    TaskContext,
)
from .base import BaseAgent

# Risk score = sum of capped components (max 100). Points per *active* anomaly by severity.
SEVERITY_POINTS = {"low": 3, "medium": 6, "high": 12, "critical": 18}
RISK_COMPONENTS = (
    ("transaction", "transaction_behaviour", 35),
    ("portfolio", "portfolio_risk", 30),
    ("cashflow", "liquidity_and_cashflow", 25),
)
DATA_GAP_POINTS = 5  # per gap, max 2 gaps -> 10


def _r(value: float) -> float:
    return round(value, 2)


def _pct(part: float, total: float) -> float:
    return round(part / total * 100, 1) if total else 0.0


def compute_metrics(client: Client, market: MarketBenchmarks | None, risk_tolerance: str) -> Metrics:
    months: dict[str, dict] = {}
    for t in client.transactions:
        m = months.setdefault(t.timestamp.strftime("%Y-%m"),
                              {"income": 0.0, "spending": 0.0, "invested": 0.0, "other": 0.0, "cats": defaultdict(float)})
        if t.direction == "credit":
            m["income"] += t.amount
        elif t.category == "investment":
            m["invested"] += t.amount
        elif t.type in SPENDING_TYPES:
            m["spending"] += t.amount
            m["cats"][t.category] += t.amount
        else:
            m["other"] += t.amount  # transfers to third parties: outflows, not consumption
    flow = [
        CashFlowMonth(
            month=key, income=_r(v["income"]), spending=_r(v["spending"]), invested=_r(v["invested"]),
            other_outflows=_r(v["other"]), net=_r(v["income"] - v["spending"] - v["invested"] - v["other"]),
            spending_by_category={c: _r(a) for c, a in sorted(v["cats"].items(), key=lambda kv: -kv[1])},
        )
        for key, v in sorted(months.items())
    ]
    n = len(flow)
    total_income = sum(m.income for m in flow)
    consumed = sum(m.spending + m.other_outflows for m in flow)
    observed_income = total_income / n if n else 0.0
    income = client.monthly_income or observed_income
    avg_spending = sum(m.spending for m in flow) / n if n else 0.0
    by_category: dict[str, float] = defaultdict(float)
    for m in flow:
        for c, a in m.spending_by_category.items():
            by_category[c] += a

    holdings = client.holdings
    total = sum(h.market_value for h in holdings)
    allocation: dict[str, float] = defaultdict(float)
    for h in holdings:
        allocation[h.asset_class] += h.market_value
    invested_positions = [h for h in holdings if h.asset_class != "cash"]
    top = max(invested_positions, key=lambda h: h.market_value, default=None)
    with_cost = [h for h in holdings if h.cost_basis]
    cost = sum(h.cost_basis for h in with_cost)
    ret = round((sum(h.market_value for h in with_cost) - cost) / cost * 100, 1) if cost else None

    benchmark = None
    if market:
        model = market.model_portfolios.get(risk_tolerance) or market.model_portfolios.get("moderate")
        if model:
            benchmark = {
                "name": model.name, "return_1y_pct": model.return_1y_pct,
                "excess_return_pct": round(ret - model.return_1y_pct, 1) if ret is not None else None,
                "risk_free_rate_pct": market.risk_free_rate_pct, "as_of": market.as_of.isoformat(),
            }

    return Metrics(
        currency=client.currency,
        total_portfolio_value=_r(total),
        allocation_pct={k: _pct(v, total) for k, v in sorted(allocation.items(), key=lambda kv: -kv[1])},
        top_holding={"symbol": top.symbol, "name": top.name, "pct": _pct(top.market_value, total),
                     "diversified": top.diversified} if top and total else None,
        hhi=round(sum((h.market_value / total) ** 2 for h in holdings) * 10_000) if total else 0,
        risky_asset_pct=_pct(allocation["equity"] + allocation["crypto"], total),
        cash_holdings=_r(allocation["cash"]),
        portfolio_return_pct=ret,
        benchmark=benchmark,
        monthly_cash_flow=flow,
        avg_monthly_income=_r(income),
        income_source="declared" if client.monthly_income else ("observed" if observed_income else "none"),
        avg_monthly_spending=_r(avg_spending),
        savings_rate_pct=round((total_income - consumed) / total_income * 100, 1) if total_income else None,
        spending_by_category={c: _r(a) for c, a in sorted(by_category.items(), key=lambda kv: -kv[1])},
        cash_buffer_months=round(allocation["cash"] / avg_spending, 1) if holdings and avg_spending > 0 else None,
    )


def score_risk(anomalies: list[Anomaly], profile: CRMProfile, risk_tolerance: str) -> tuple[int, list[RiskComponent]]:
    """Transparent 0-100 score: every point is traceable to an anomaly or a data gap."""
    breakdown = []
    for category, component, cap in RISK_COMPONENTS:
        active = [a for a in anomalies if a.category == category and a.active]
        raw = sum(SEVERITY_POINTS[a.severity] for a in active)
        if active:
            counts = Counter(a.severity for a in active)
            detail = ", ".join(f"{counts[s]} {s}" for s in ("critical", "high", "medium", "low") if counts[s])
            noun = "anomaly" if len(active) == 1 else "anomalies"
            reason = f"{len(active)} active {noun} ({detail}) = {raw} points" + (f", capped at {cap}" if raw > cap else "")
        else:
            reason = "no active anomalies"
        breakdown.append(RiskComponent(component=component, points=min(cap, raw), max_points=cap, reason=reason))
    gaps = [g for g, present in (("risk tolerance unknown", risk_tolerance == "unknown"),
                                 (f"KYC status '{profile.kyc_status}'", profile.kyc_status != "verified")) if present]
    breakdown.append(RiskComponent(
        component="data_and_compliance_gaps", points=DATA_GAP_POINTS * len(gaps), max_points=2 * DATA_GAP_POINTS,
        reason=", ".join(gaps) or "risk tolerance known and KYC verified",
    ))
    return sum(c.points for c in breakdown), breakdown


def compare_with_history(anomalies: list[Anomaly], risk_score: int, history: ClientHistory) -> MemoryContext:
    ctx = MemoryContext(
        previous_runs=len(history.runs),
        new_anomalies=[a.id for a in anomalies if a.status == "new"],
        recurring_anomalies=[a.id for a in anomalies if a.status == "recurring"],
        previously_dismissed=[a.id for a in anomalies if a.previously_dismissed],
    )
    last = history.last_completed_run()
    if not last:
        ctx.changes_summary = ["First review on record for this client, so there is no earlier run to compare against."]
        return ctx
    since = f"{last.run_at:%Y-%m-%d}"
    ctx.last_run_at, ctx.last_risk_score = last.run_at, last.risk_score
    ctx.resolved_since_last_run = sorted(set(last.anomaly_ids) - {a.id for a in anomalies})
    lines = []
    if last.risk_score is not None:
        ctx.risk_score_change = risk_score - last.risk_score
        if ctx.risk_score_change:
            verb = "rose" if ctx.risk_score_change > 0 else "fell"
            lines.append(f"Risk score {verb} from {last.risk_score} to {risk_score} since the review on {since}.")
        else:
            lines.append(f"Risk score unchanged at {risk_score} since the review on {since}.")
    lines.append(f"{len(ctx.new_anomalies)} new and {len(ctx.recurring_anomalies)} recurring anomalies; "
                 f"{len(ctx.resolved_since_last_run)} resolved since then.")
    if ctx.previously_dismissed:
        lines.append(f"{len(ctx.previously_dismissed)} finding(s) previously dismissed by the advisor are suppressed.")
    ctx.changes_summary = lines
    return ctx


class AnalyzerAgent(BaseAgent):
    name = "analyzer"

    def handle(self, context: TaskContext) -> AgentResult:
        fetched = context.data("fetch_data")
        client: Client = fetched["client"]
        profile: CRMProfile = fetched["profile"]
        review = context.human_review
        risk_tolerance = self._effective_risk_tolerance(profile, review)
        metrics = compute_metrics(client, fetched.get("market"), risk_tolerance)

        warnings: list[str] = []
        detection = self.call_tool(
            context, "anomaly_detection", transactions=client.transactions, holdings=client.holdings,
            metrics=metrics, risk_tolerance=risk_tolerance, base_currency=client.currency,
            monthly_income=metrics.avg_monthly_income or None,
        )
        if detection.ok:
            anomalies: list[Anomaly] = detection.data["anomalies"]
            for error in detection.data["detector_errors"]:
                warnings.append(f"detector failed: {error}")
                context.degrade(self.name, f"anomaly detector failed: {error}", 0.05)
        else:
            anomalies = []
            warnings.append(f"anomaly detection unavailable: {detection.error}")
            context.degrade(self.name, "anomaly detection unavailable; risk score covers data gaps only", 0.30)

        history = context.history or ClientHistory(client_id=context.client_id)
        self._apply_memory(anomalies, history)
        self._apply_review(anomalies, review)
        anomalies.sort(key=lambda a: (not a.active, -SEVERITY_RANK[a.severity], a.id))
        risk_score, breakdown = score_risk(anomalies, profile, risk_tolerance)
        memory = compare_with_history(anomalies, risk_score, history)

        level = logging.DEBUG if context.result("analyze") else logging.INFO  # quieter on re-analysis
        for a in anomalies:
            log_event(self.log, "anomaly_detected", f"{a.severity.upper()} {a.type} ({a.status})"
                      + ("" if a.active else " [suppressed by advisor]"),
                      level=level if a.active else logging.DEBUG, anomaly_id=a.id, severity=a.severity)
        log_event(self.log, "risk_scored", f"risk score {risk_score}/100 from {sum(a.active for a in anomalies)} "
                  f"active anomalies", risk_score=risk_score)

        return AgentResult(
            agent=self.name,
            status="partial" if warnings else "success",
            warnings=warnings,
            data={"metrics": metrics, "anomalies": anomalies, "risk_score": risk_score, "risk_breakdown": breakdown,
                  "memory_context": memory, "risk_tolerance": risk_tolerance},
        )

    @staticmethod
    def _effective_risk_tolerance(profile: CRMProfile, review: HumanReview | None) -> str:
        overrides = [d.value for d in (review.decisions if review else []) if d.action == "override_risk_tolerance"]
        return overrides[-1] if overrides else profile.risk_tolerance

    @staticmethod
    def _apply_memory(anomalies: list[Anomaly], history: ClientHistory) -> None:
        """Mark recurring findings and re-apply past advisor decisions (dismissals, severity overrides)."""
        dismissed, severities = history.dismissed(), history.severity_overrides()

        def by(o: OverrideRecord) -> str:
            when = f" on {o.decided_at:%Y-%m-%d}" if o.decided_at else ""
            return f"({o.reviewer}{when})" + (f": {o.note}" if o.note else "")

        for a in anomalies:
            if record := history.anomaly_history.get(a.id):
                a.status, a.times_seen_before = "recurring", record.times_seen
            if override := severities.get(a.id):
                a.original_severity, a.severity = a.severity, override.value
                a.human_note = f"severity previously set to {override.value} by advisor {by(override)}"
            if override := dismissed.get(a.id):
                a.previously_dismissed = True
                a.human_note = f"previously dismissed by advisor {by(override)}"

    @staticmethod
    def _apply_review(anomalies: list[Anomaly], review: HumanReview | None) -> None:
        by_id = {a.id: a for a in anomalies}
        for d in review.decisions if review else []:
            target = by_id.get(d.anomaly_id or "")
            if target is None:
                continue
            if d.action == "dismiss":
                target.dismissed = True
                target.human_note = f"dismissed by {review.reviewer}" + (f": {d.note}" if d.note else "")
            elif d.action == "override_severity":
                target.original_severity, target.severity = target.severity, d.value
                target.human_note = f"severity set to {d.value} by {review.reviewer}" + (f": {d.note}" if d.note else "")
