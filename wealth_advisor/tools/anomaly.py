"""AnomalyDetectionTool: deterministic, explainable detectors (statistics + rules). No ML, no LLM.

Each detector is a pure function `(DetectionInput, AnomalyThresholds) -> list[Anomaly]`, so it can be
tested in isolation, and adding a rule means one function plus one entry in DETECTORS.
Anomaly ids are stable fingerprints ("<type>:<key>") so the same finding can be matched across runs.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from ..config import AnomalyThresholds
from ..models import SEVERITY_RANK, Anomaly, Holding, Metrics, Transaction
from .base import Tool


@dataclass(frozen=True)
class DetectionInput:
    transactions: list[Transaction]
    holdings: list[Holding]
    metrics: Metrics
    risk_tolerance: str
    base_currency: str
    monthly_income: float | None


def _money(amount: float, currency: str) -> str:
    return f"{currency} {amount:,.2f}"


def _when(t: Transaction) -> str:
    return t.timestamp.strftime("%Y-%m-%d %H:%M")


def _txn(t: Transaction) -> dict[str, Any]:
    return {
        "id": t.id,
        "timestamp": t.timestamp.isoformat(timespec="minutes"),
        "amount": t.amount,
        "type": t.type,
        "category": t.category,
        "counterparty": t.counterparty,
        "currency": t.currency,
        "country": t.country,
    }


def _debits(d: DetectionInput) -> list[Transaction]:
    return [t for t in d.transactions if t.direction == "debit"]


def _key(name: str | None) -> str:
    return (name or "").strip().lower()


# --------------------------------------------------------------------------- statistical
def detect_zscore_outliers(d: DetectionInput, th: AnomalyThresholds) -> list[Anomaly]:
    by_category: dict[str, list[Transaction]] = defaultdict(list)
    for t in _debits(d):
        by_category[t.category].append(t)
    found = []
    for category, txns in by_category.items():
        if len(txns) <= th.zscore_min_samples:
            continue
        for t in txns:
            # Leave-one-out baseline: a single huge outlier cannot inflate the standard deviation
            # enough to hide itself. ponytail: O(n^2) per category, use running sums for big ledgers.
            others = [o.amount for o in txns if o is not t]
            sd = statistics.pstdev(others)
            if sd == 0:
                continue
            mean = statistics.fmean(others)
            z = (t.amount - mean) / sd
            if z > th.zscore:
                found.append(Anomaly(
                    id=f"zscore_outlier:{t.id}", type="zscore_outlier", category="transaction",
                    severity="high" if z > 2 * th.zscore else "medium",
                    evidence={"transaction": _txn(t), "z_score": round(z, 1), "category_mean": round(mean, 2),
                              "category_std": round(sd, 2), "sample_size": len(others)},
                    explanation=(f"{_money(t.amount, d.base_currency)} {category} payment to {t.counterparty or 'unknown'} "
                                 f"on {_when(t)} is {z:.1f} standard deviations above the client's usual {category} "
                                 f"spend (mean {_money(mean, d.base_currency)})."),
                    rule_or_method=f"per-category leave-one-out z-score > {th.zscore:g}",
                ))
    return found


def detect_iqr_outliers(d: DetectionInput, th: AnomalyThresholds) -> list[Anomaly]:
    card = [t for t in _debits(d) if t.type == "card"]
    if len(card) < th.iqr_min_samples:
        return []
    q1, _, q3 = statistics.quantiles([t.amount for t in card], n=4)
    iqr = q3 - q1
    fence = q3 + th.iqr_multiplier * iqr
    if iqr <= 0:
        return []
    return [
        Anomaly(
            id=f"iqr_outlier:{t.id}", type="iqr_outlier", category="transaction",
            severity="medium" if t.amount > q3 + 2 * th.iqr_multiplier * iqr else "low",
            evidence={"transaction": _txn(t), "q1": round(q1, 2), "q3": round(q3, 2), "upper_fence": round(fence, 2)},
            explanation=(f"Card payment of {_money(t.amount, d.base_currency)} at {t.counterparty or 'unknown'} on "
                         f"{_when(t)} is above the upper fence of {_money(fence, d.base_currency)} for card spending "
                         f"(Q3 + {th.iqr_multiplier:g} x IQR)."),
            rule_or_method=f"IQR outlier on card amounts (> Q3 + {th.iqr_multiplier:g} x IQR)",
        )
        for t in card
        if t.amount > fence
    ]


# --------------------------------------------------------------------------- transaction rules
def detect_large_transactions(d: DetectionInput, th: AnomalyThresholds) -> list[Anomaly]:
    if not d.monthly_income:
        return []
    limit = d.monthly_income * th.large_txn_income_pct / 100
    found = []
    for t in _debits(d):
        if t.amount > limit:
            share = t.amount / d.monthly_income * 100
            found.append(Anomaly(
                id=f"large_transaction:{t.id}", type="large_transaction", category="transaction",
                severity="critical" if share >= 100 else "high",
                evidence={"transaction": _txn(t), "monthly_income": d.monthly_income, "share_of_income_pct": round(share, 1),
                          "threshold_pct": th.large_txn_income_pct},
                explanation=(f"{_money(t.amount, d.base_currency)} {t.type.replace('_', ' ')} to {t.counterparty or 'unknown'} "
                             f"on {_when(t)} equals {share:.0f}% of monthly income "
                             f"({_money(d.monthly_income, d.base_currency)}); threshold is {th.large_txn_income_pct:g}%."),
                rule_or_method=f"single debit > {th.large_txn_income_pct:g}% of monthly income",
            ))
    return found


def detect_new_counterparty_transfers(d: DetectionInput, th: AnomalyThresholds) -> list[Anomaly]:
    ordered = sorted(d.transactions, key=lambda t: t.timestamp)
    if not ordered:
        return []
    # The first `baseline_days` only build the list of known counterparties.
    baseline_end = ordered[0].timestamp + timedelta(days=th.baseline_days)
    seen: set[str] = set()
    found = []
    for t in ordered:
        key = _key(t.counterparty)
        if (t.direction == "debit" and t.type == "transfer" and key and key not in seen
                and t.timestamp >= baseline_end and t.amount >= th.new_counterparty_min_amount):
            found.append(Anomaly(
                id=f"new_counterparty_transfer:{t.id}", type="new_counterparty_transfer", category="transaction",
                severity="high",
                evidence={"transaction": _txn(t), "baseline_days": th.baseline_days,
                          "min_amount": th.new_counterparty_min_amount},
                explanation=(f"First-ever payment to {t.counterparty}: {_money(t.amount, d.base_currency)} transfer on "
                             f"{_when(t)}; this counterparty does not appear anywhere in the earlier history."),
                rule_or_method=(f"transfer >= {_money(th.new_counterparty_min_amount, d.base_currency)} to a counterparty "
                                f"unseen in prior history (after a {th.baseline_days}-day baseline)"),
            ))
        if key:
            seen.add(key)
    return found


def detect_velocity_bursts(d: DetectionInput, th: AnomalyThresholds) -> list[Anomaly]:
    card = sorted((t for t in _debits(d) if t.type == "card"), key=lambda t: t.timestamp)
    window = timedelta(minutes=th.velocity_window_minutes)
    found, i = [], 0
    while i < len(card):
        j = i
        while j < len(card) and card[j].timestamp - card[i].timestamp <= window:
            j += 1
        if j - i < th.velocity_count:
            i += 1
            continue
        burst = card[i:j]
        minutes = (burst[-1].timestamp - burst[0].timestamp).total_seconds() / 60
        total = sum(t.amount for t in burst)
        merchants = ", ".join(dict.fromkeys(t.counterparty or "unknown" for t in burst))
        found.append(Anomaly(
            id=f"velocity_burst:{burst[0].id}", type="velocity_burst", category="transaction",
            severity="high" if len(burst) >= 2 * th.velocity_count else "medium",
            evidence={"transactions": [_txn(t) for t in burst], "count": len(burst),
                      "span_minutes": round(minutes), "total": round(total, 2)},
            explanation=(f"{len(burst)} card payments totalling {_money(total, d.base_currency)} within {minutes:.0f} minutes "
                         f"on {burst[0].timestamp:%Y-%m-%d} ({merchants}); rapid repeated small charges can indicate "
                         "card testing or a compromised card."),
            rule_or_method=f">= {th.velocity_count} card payments within {th.velocity_window_minutes} minutes",
        ))
        i = j
    return found


def detect_unusual_hours(d: DetectionInput, th: AnomalyThresholds) -> list[Anomaly]:
    return [
        Anomaly(
            id=f"unusual_hour:{t.id}", type="unusual_hour", category="transaction",
            severity="medium" if t.amount >= 10 * th.unusual_hour_min_amount else "low",
            evidence={"transaction": _txn(t), "hour": t.timestamp.hour,
                      "window": f"{th.unusual_hour_start:02d}:00-{th.unusual_hour_end:02d}:00"},
            explanation=(f"{_money(t.amount, d.base_currency)} {t.type.replace('_', ' ')} to {t.counterparty or 'unknown'} "
                         f"at {t.timestamp:%H:%M} on {t.timestamp:%Y-%m-%d}, outside normal activity hours."),
            rule_or_method=(f"debit >= {_money(th.unusual_hour_min_amount, d.base_currency)} between "
                            f"{th.unusual_hour_start:02d}:00 and {th.unusual_hour_end:02d}:00"),
        )
        for t in _debits(d)
        if th.unusual_hour_start <= t.timestamp.hour < th.unusual_hour_end and t.amount >= th.unusual_hour_min_amount
    ]


def detect_duplicates(d: DetectionInput, th: AnomalyThresholds) -> list[Anomaly]:
    groups: dict[tuple[str, float], list[Transaction]] = defaultdict(list)
    for t in _debits(d):
        if t.counterparty:
            groups[(_key(t.counterparty), round(t.amount, 2))].append(t)
    window = timedelta(minutes=th.duplicate_window_minutes)
    found = []
    for txns in groups.values():
        txns.sort(key=lambda t: t.timestamp)
        for prev, cur in zip(txns, txns[1:]):
            gap = cur.timestamp - prev.timestamp
            if gap <= window:
                minutes = gap.total_seconds() / 60
                found.append(Anomaly(
                    id=f"duplicate_transaction:{cur.id}", type="duplicate_transaction", category="transaction",
                    severity="medium",
                    evidence={"original": _txn(prev), "duplicate": _txn(cur), "minutes_apart": round(minutes, 1)},
                    explanation=(f"Two identical {_money(cur.amount, d.base_currency)} charges at {cur.counterparty} "
                                 f"{minutes:.0f} minutes apart ({_when(prev)} and {cur.timestamp:%H:%M}); "
                                 "likely a duplicate charge."),
                    rule_or_method=f"same amount and merchant within {th.duplicate_window_minutes} minutes",
                ))
    return found


def detect_cross_border_transfers(d: DetectionInput, th: AnomalyThresholds) -> list[Anomaly]:
    found = []
    for t in _debits(d):
        if t.type != "transfer":
            continue
        high_risk = t.country in th.high_risk_countries
        foreign = t.currency != d.base_currency
        if not (high_risk or foreign):
            continue
        reasons = ([f"instructed in {t.currency}"] if foreign else []) + (
            [f"sent to high-risk jurisdiction {t.country}"] if high_risk else [])
        found.append(Anomaly(
            id=f"cross_border_transfer:{t.id}", type="cross_border_transfer", category="transaction",
            severity=("critical" if t.amount >= th.new_counterparty_min_amount else "high") if high_risk else "medium",
            evidence={"transaction": _txn(t), "foreign_currency": foreign, "high_risk_country": high_risk},
            explanation=(f"{_money(t.amount, d.base_currency)} transfer to {t.counterparty or 'unknown'} "
                         f"({t.country or 'country unknown'}) on {_when(t)} was {' and '.join(reasons)}."),
            rule_or_method="transfer in a foreign currency or to a high-risk jurisdiction",
        ))
    return found


# --------------------------------------------------------------------------- trend and risk signals
def detect_spending_trend(d: DetectionInput, th: AnomalyThresholds) -> list[Anomaly]:
    months = d.metrics.monthly_cash_flow
    found = []
    for prev, cur in zip(months, months[1:]):
        if prev.spending <= 0:
            continue
        change = (cur.spending - prev.spending) / prev.spending * 100
        if change <= th.spending_trend_pct:
            continue
        deltas = {c: cur.spending_by_category.get(c, 0) - prev.spending_by_category.get(c, 0)
                  for c in set(cur.spending_by_category) | set(prev.spending_by_category)}
        drivers = sorted(((c, v) for c, v in deltas.items() if v > 0), key=lambda kv: -kv[1])[:3]
        driver_text = ", ".join(f"{c} (+{_money(v, d.base_currency)})" for c, v in drivers) or "no single category"
        found.append(Anomaly(
            id=f"spending_trend:{cur.month}", type="spending_trend", category="cashflow",
            severity="high" if change > 2 * th.spending_trend_pct else "medium",
            evidence={"month": cur.month, "previous_month": prev.month, "spending": cur.spending,
                      "previous_spending": prev.spending, "change_pct": round(change, 1),
                      "top_increases": {c: round(v, 2) for c, v in drivers}},
            explanation=(f"Spending rose {change:.0f}% month over month ({_money(prev.spending, d.base_currency)} in "
                         f"{prev.month} to {_money(cur.spending, d.base_currency)} in {cur.month}), driven mainly by "
                         f"{driver_text}."),
            rule_or_method=f"month-over-month spending increase > {th.spending_trend_pct:g}%",
        ))
    return found


def detect_low_cash_buffer(d: DetectionInput, th: AnomalyThresholds) -> list[Anomaly]:
    months = d.metrics.cash_buffer_months
    if months is None or months >= th.min_cash_buffer_months:
        return []
    m = d.metrics
    return [Anomaly(
        id="low_cash_buffer:portfolio", type="low_cash_buffer", category="cashflow",
        severity="high" if months < 1 else "medium",
        evidence={"cash_holdings": m.cash_holdings, "avg_monthly_spending": m.avg_monthly_spending,
                  "months": months, "threshold_months": th.min_cash_buffer_months},
        explanation=(f"Cash holdings of {_money(m.cash_holdings, d.base_currency)} cover only {months:.1f} months of "
                     f"average spending ({_money(m.avg_monthly_spending, d.base_currency)}/month); the guideline is "
                     f"at least {th.min_cash_buffer_months:g} months."),
        rule_or_method=f"cash / average monthly spending < {th.min_cash_buffer_months:g} months",
    )]


def detect_concentration(d: DetectionInput, th: AnomalyThresholds) -> list[Anomaly]:
    total = d.metrics.total_portfolio_value
    if total <= 0:
        return []
    found = []
    for h in d.holdings:
        if h.asset_class == "cash" or h.diversified:
            continue
        weight = h.market_value / total * 100
        if weight > th.concentration_pct:
            found.append(Anomaly(
                id=f"concentration:{h.symbol}", type="concentration", category="portfolio",
                severity="critical" if weight > 1.5 * th.concentration_pct else "high",
                evidence={"symbol": h.symbol, "name": h.name, "market_value": h.market_value,
                          "weight_pct": round(weight, 1), "threshold_pct": th.concentration_pct},
                explanation=(f"{h.symbol} ({h.name or h.asset_class}) is {weight:.1f}% of the portfolio "
                             f"({_money(h.market_value, d.base_currency)}), above the "
                             f"{th.concentration_pct:g}% single-position limit."),
                rule_or_method=f"single non-diversified holding > {th.concentration_pct:g}% of portfolio",
            ))
    return found


def detect_allocation_mismatch(d: DetectionInput, th: AnomalyThresholds) -> list[Anomaly]:
    limit = th.max_risky_allocation_pct.get(d.risk_tolerance)
    risky = d.metrics.risky_asset_pct
    if limit is None or d.metrics.total_portfolio_value <= 0 or risky <= limit:
        return []
    return [Anomaly(
        id=f"allocation_mismatch:{d.risk_tolerance}", type="allocation_mismatch", category="portfolio",
        severity="critical" if risky - limit >= 20 else "high",
        evidence={"risk_tolerance": d.risk_tolerance, "risky_pct": risky, "limit_pct": limit,
                  "allocation_pct": d.metrics.allocation_pct},
        explanation=(f"Equities and crypto make up {risky:.1f}% of the portfolio, above the {limit:g}% ceiling "
                     f"for a {d.risk_tolerance} risk profile."),
        rule_or_method=f"equity + crypto share above the ceiling for the CRM risk tolerance ({limit:g}%)",
    )]


def detect_drawdowns(d: DetectionInput, th: AnomalyThresholds) -> list[Anomaly]:
    found = []
    for h in d.holdings:
        reference, basis = (h.peak_value, "peak") if h.peak_value else (h.cost_basis, "cost basis")
        if not reference:
            continue
        drawdown = (reference - h.market_value) / reference * 100
        if drawdown > th.drawdown_pct:
            found.append(Anomaly(
                id=f"holding_drawdown:{h.symbol}", type="holding_drawdown", category="portfolio",
                severity="high" if drawdown > 2 * th.drawdown_pct else "medium",
                evidence={"symbol": h.symbol, "market_value": h.market_value, "reference_value": reference,
                          "reference": basis, "drawdown_pct": round(drawdown, 1), "threshold_pct": th.drawdown_pct},
                explanation=(f"{h.symbol} is down {drawdown:.1f}% from its {basis} "
                             f"({_money(reference, d.base_currency)} to {_money(h.market_value, d.base_currency)})."),
                rule_or_method=f"holding drawdown from peak (or cost) > {th.drawdown_pct:g}%",
            ))
    return found


Detector = Callable[[DetectionInput, AnomalyThresholds], list[Anomaly]]
DETECTORS: tuple[Detector, ...] = (
    detect_zscore_outliers,
    detect_iqr_outliers,
    detect_large_transactions,
    detect_new_counterparty_transfers,
    detect_velocity_bursts,
    detect_unusual_hours,
    detect_duplicates,
    detect_cross_border_transfers,
    detect_spending_trend,
    detect_low_cash_buffer,
    detect_concentration,
    detect_allocation_mismatch,
    detect_drawdowns,
)


class AnomalyDetectionTool(Tool):
    name = "anomaly_detection"
    description = "Run statistical and rule-based anomaly detectors over transactions, holdings and metrics."

    def __init__(self, thresholds: AnomalyThresholds | None = None, detectors: tuple[Detector, ...] = DETECTORS) -> None:
        self.thresholds = thresholds or AnomalyThresholds()
        self.detectors = detectors

    def execute(
        self,
        *,
        transactions: list[Transaction],
        holdings: list[Holding],
        metrics: Metrics,
        risk_tolerance: str,
        base_currency: str,
        monthly_income: float | None = None,
    ) -> dict[str, Any]:
        data = DetectionInput(transactions, holdings, metrics, risk_tolerance, base_currency, monthly_income)
        anomalies: list[Anomaly] = []
        errors: list[str] = []
        for detector in self.detectors:
            try:
                anomalies.extend(detector(data, self.thresholds))
            except Exception as exc:  # one broken rule must not hide the other rules' findings
                errors.append(f"{detector.__name__}: {type(exc).__name__}: {exc}")
        anomalies.sort(key=lambda a: (-SEVERITY_RANK[a.severity], a.id))
        return {"anomalies": anomalies, "detector_errors": errors}
