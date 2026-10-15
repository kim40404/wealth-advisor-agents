"""AdvisorAgent: turns analysis into 3-6 recommendations; an LLM (optional) only improves the wording."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from ..models import (
    SEVERITY_RANK,
    AdvisoryNarrative,
    AgentResult,
    Anomaly,
    Client,
    CRMProfile,
    Insight,
    Metrics,
    TaskContext,
)
from .base import BaseAgent

_PRIORITY_OF_SEVERITY = {"critical": "urgent", "high": "high", "medium": "medium", "low": "low"}
_PRIORITY_RANK = {"urgent": 4, "high": 3, "medium": 2, "low": 1}
VERIFY_TYPES = ("new_counterparty_transfer", "large_transaction", "cross_border_transfer", "unusual_hour")
CARD_TYPES = ("duplicate_transaction", "velocity_burst", "zscore_outlier", "iqr_outlier")
PORTFOLIO_TYPES = ("concentration", "allocation_mismatch", "holding_drawdown")
MAX_RECOMMENDATIONS = 6
MIN_RECOMMENDATIONS = 3


@dataclass
class _Draft:
    action: str
    rationale: str
    priority: str
    linked: list[Anomaly]
    base_confidence: float


def _money(amount: float, currency: str) -> str:
    return f"{currency} {amount:,.2f}"


def _priority(anomalies: list[Anomaly]) -> str:
    return _PRIORITY_OF_SEVERITY[max(anomalies, key=lambda a: SEVERITY_RANK[a.severity]).severity]


def _rationale(anomalies: list[Anomaly]) -> str:
    text = " ".join(a.explanation for a in anomalies[:2])
    return text + (f" (+{len(anomalies) - 2} related signal(s).)" if len(anomalies) > 2 else "")


def build_recommendations(active: list[Anomaly], metrics: Metrics, profile: CRMProfile, risk_tolerance: str,
                          report_confidence: float) -> list[Insight]:
    """Deterministic rules: anomaly groups -> actions. Every number comes from the analysis."""
    ccy = metrics.currency
    by_type: dict[str, list[Anomaly]] = defaultdict(list)
    for a in active:
        by_type[a.type].append(a)
    drafts: list[_Draft] = []

    verify = [a for t in VERIFY_TYPES for a in by_type[t]]
    if verify:
        txns = {a.evidence["transaction"]["id"]: a.evidence["transaction"] for a in verify}
        largest = max(txns.values(), key=lambda t: t["amount"])
        drafts.append(_Draft(
            f"Contact the client to verify {len(txns)} unusual outgoing payment(s), starting with "
            f"{_money(largest['amount'], ccy)} to {largest['counterparty']} on {largest['timestamp'][:10]}; "
            "escalate to compliance if the client does not recognise them.",
            _rationale(verify), _priority(verify), verify, 0.9))

    card = [a for t in CARD_TYPES for a in by_type[t]]
    if card:
        parts = [f"dispute the duplicate {_money(a.evidence['duplicate']['amount'], ccy)} charge at "
                 f"{a.evidence['duplicate']['counterparty']}" for a in by_type["duplicate_transaction"]]
        parts += [f"check the {a.evidence['count']} rapid card payments on {a.evidence['transactions'][0]['timestamp'][:10]} "
                  "for card compromise and consider reissuing the card" for a in by_type["velocity_burst"]]
        outliers = {a.evidence["transaction"]["id"]: a.evidence["transaction"]
                    for a in by_type["zscore_outlier"] + by_type["iqr_outlier"]}
        parts += [f"confirm the {_money(t['amount'], ccy)} {t['category']} payment at {t['counterparty']}"
                  for t in outliers.values()]
        drafts.append(_Draft("Review flagged card activity with the client: " + "; ".join(parts) + ".",
                             _rationale(card), _priority(card), card, 0.85))

    for a in by_type["concentration"]:
        e = a.evidence
        drafts.append(_Draft(
            f"Reduce the {e['symbol']} position from {e['weight_pct']}% to below {e['threshold_pct']:g}% of the "
            "portfolio, phasing sales over 3-6 months to manage tax impact.",
            a.explanation, _priority([a]), [a], 0.9))

    for a in by_type["allocation_mismatch"]:
        e = a.evidence
        drafts.append(_Draft(
            f"Rebalance toward a {e['risk_tolerance']} allocation (equities and crypto now {e['risky_pct']}% vs a "
            f"{e['limit_pct']:g}% ceiling), or re-confirm the client's risk tolerance and record it in the CRM.",
            a.explanation, _priority([a]), [a], 0.9))

    if drawdowns := by_type["holding_drawdown"]:
        names = ", ".join(f"{a.evidence['symbol']} (down {a.evidence['drawdown_pct']}%)" for a in drawdowns)
        drafts.append(_Draft(
            f"Review the investment case for {names} and decide whether to hold, trim or harvest the tax loss.",
            _rationale(drawdowns), _priority(drawdowns), drawdowns, 0.8))

    for a in by_type["low_cash_buffer"]:
        e = a.evidence
        target = e["avg_monthly_spending"] * e["threshold_months"]
        drafts.append(_Draft(
            f"Build the emergency fund to at least {e['threshold_months']:g} months of spending "
            f"(about {_money(target, ccy)}); it currently covers {e['months']} months.",
            a.explanation, _priority([a]), [a], 0.9))

    for a in by_type["spending_trend"]:
        e = a.evidence
        drivers = ", ".join(e["top_increases"]) or "several categories"
        drafts.append(_Draft(
            f"Review the monthly budget with the client: spending rose {e['change_pct']}% in {e['month']}, "
            f"led by {drivers}.",
            a.explanation, _priority([a]), [a], 0.8))

    if profile.source == "default":
        drafts.append(_Draft(
            "Complete the client's CRM profile (risk tolerance, goals, KYC) before acting on suitability-sensitive advice.",
            "No CRM profile was available, so the portfolio could not be checked against a confirmed risk tolerance.",
            "high", [], 0.95))
    elif profile.kyc_status != "verified":
        drafts.append(_Draft(f"Refresh the client's KYC documentation (current status: {profile.kyc_status}).",
                             "Advice should not be acted on until KYC is verified.", "high", [], 0.95))

    # Healthy clients still get a short, useful plan.
    fillers = []
    if not any(by_type[t] for t in PORTFOLIO_TYPES) and metrics.top_holding:
        fillers.append(_Draft(
            "Keep the current allocation and rebalance at the next scheduled review.",
            f"No concentration, drawdown or allocation issues: the largest position ({metrics.top_holding['symbol']}) "
            f"is {metrics.top_holding['pct']}% and equities plus crypto are {metrics.risky_asset_pct}% of the portfolio.",
            "low", [], 0.8))
    if profile.goals:
        fillers.append(_Draft(f"Confirm progress toward the client's goal: {profile.goals[0]}.",
                              "Goal recorded in the CRM; progress should be reviewed at every meeting.", "low", [], 0.75))
    if metrics.savings_rate_pct and metrics.savings_rate_pct > 0:
        fillers.append(_Draft(
            f"Maintain the {metrics.savings_rate_pct}% savings rate and direct surplus cash flow to long-term investments.",
            f"Average monthly income {_money(metrics.avg_monthly_income, ccy)} vs spending "
            f"{_money(metrics.avg_monthly_spending, ccy)}.", "low", [], 0.75))
    fillers.append(_Draft("Schedule the next portfolio review within 6 months.",
                          "Regular reviews keep the profile, goals and allocation current.", "low", [], 0.7))
    for filler in fillers:
        if len(drafts) >= MIN_RECOMMENDATIONS:
            break
        drafts.append(filler)

    drafts.sort(key=lambda d: -_PRIORITY_RANK[d.priority])  # stable: rule order breaks ties
    return [
        Insight(id=f"R{i}", action=d.action, rationale=d.rationale, priority=d.priority,
                linked_anomalies=[a.id for a in d.linked], confidence=round(d.base_confidence * report_confidence, 2))
        for i, d in enumerate(drafts[:MAX_RECOMMENDATIONS], 1)
    ]


def build_facts(client: Client, profile: CRMProfile, analysis: dict[str, Any], recommendations: list[Insight],
                confidence: float) -> dict[str, Any]:
    """The only input the LLM sees. Everything in it is computed deterministically."""
    m: Metrics = analysis["metrics"]
    anomalies: list[Anomaly] = analysis["anomalies"]
    active = [a for a in anomalies if a.active]
    return {
        "client": {"name": client.name, "risk_tolerance": analysis["risk_tolerance"], "goals": profile.goals,
                   "investment_horizon_years": profile.investment_horizon_years},
        "currency": client.currency,
        "risk_score": analysis["risk_score"],
        "risk_score_scale": 100,
        "confidence_pct": round(confidence * 100),
        "key_metrics": {
            "portfolio_value": m.total_portfolio_value, "top_holding": m.top_holding,
            "equity_and_crypto_pct": m.risky_asset_pct, "avg_monthly_income": m.avg_monthly_income,
            "avg_monthly_spending": m.avg_monthly_spending, "savings_rate_pct": m.savings_rate_pct,
            "cash_buffer_months": m.cash_buffer_months, "portfolio_return_pct": m.portfolio_return_pct,
            "benchmark": m.benchmark,
        },
        "anomaly_counts": {"active": len(active),
                           "high_or_critical": sum(SEVERITY_RANK[a.severity] >= 3 for a in active),
                           "suppressed_by_advisor": len(anomalies) - len(active)},
        "anomalies": [{"id": a.id, "severity": a.severity, "status": a.status, "explanation": a.explanation}
                      for a in active[:8]],
        "changes_since_last_review": analysis["memory_context"].changes_summary,
        "recommendations": [{"id": r.id, "priority": r.priority, "action": r.action, "rationale": r.rationale}
                            for r in recommendations],
    }


class AdvisorAgent(BaseAgent):
    name = "advisor"

    def handle(self, context: TaskContext) -> AgentResult:
        analysis = context.data("analyze")
        fetched = context.data("fetch_data")
        client, profile = fetched["client"], fetched["profile"]
        active = [a for a in analysis["anomalies"] if a.active]
        recommendations = build_recommendations(active, analysis["metrics"], profile, analysis["risk_tolerance"],
                                                context.confidence)
        facts = build_facts(client, profile, analysis, recommendations, context.confidence)

        llm = self.call_tool(context, "llm", facts=facts)
        if not llm.ok:  # even the fallback failed: keep the deterministic recommendations, no narrative
            return AgentResult(agent=self.name, status="partial",
                               warnings=[f"narrative unavailable: {llm.error}"],
                               data={"recommendations": recommendations, "summary": "", "llm_used": "none",
                                     "llm_fallback_reason": llm.error})

        narrative: AdvisoryNarrative = llm.data["narrative"]
        wording = {r.id: r for r in narrative.recommendations}
        recommendations = [
            r.model_copy(update={"action": wording[r.id].action, "rationale": wording[r.id].rationale})
            for r in recommendations
        ]
        return AgentResult(
            agent=self.name, status="success",
            data={"recommendations": recommendations, "summary": narrative.summary,
                  "llm_used": llm.data["provider"], "llm_fallback_reason": llm.data["fallback_reason"]},
        )
