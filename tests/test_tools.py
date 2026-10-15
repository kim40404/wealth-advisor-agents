import json
import time
from datetime import datetime

import pytest
from pydantic import ValidationError

from wealth_advisor.agents.analyzer import compute_metrics
from wealth_advisor.config import DATA_DIR, AnomalyThresholds
from wealth_advisor.models import Client, Holding, Metrics, Transaction
from wealth_advisor.tools.anomaly import (
    AnomalyDetectionTool,
    DetectionInput,
    detect_concentration,
    detect_cross_border_transfers,
)
from wealth_advisor.tools.base import NotFoundError, Tool, ToolError, TransientToolError
from wealth_advisor.tools.client_data import ClientDataTool
from wealth_advisor.tools.crm import CRMTool, MockCRMClient
from wealth_advisor.tools.llm import GroqProvider, LLMProvider, LLMTool, ungrounded_numbers
from wealth_advisor.tools.registry import ToolRegistry


# --------------------------------------------------------------------------- helpers
def load_valid(file_stem):
    """Client from a sample file, keeping only rows that validate (like the DataFetcher does)."""
    raw = json.loads((DATA_DIR / "clients" / f"{file_stem}.json").read_text(encoding="utf-8"))

    def valid(model, rows, defaults=None):
        out = []
        for row in rows:
            try:
                out.append(model.model_validate({**(defaults or {}), **{k: v for k, v in row.items() if v is not None}}))
            except ValidationError:
                pass
        return out

    return Client(client_id=raw["client_id"], name=raw["name"], currency="USD", monthly_income=raw.get("monthly_income"),
                  transactions=valid(Transaction, raw["transactions"], {"currency": "USD"}),
                  holdings=valid(Holding, raw["holdings"]))


def detect(file_stem, risk_tolerance):
    client = load_valid(file_stem)
    metrics = compute_metrics(client, None, risk_tolerance)
    return AnomalyDetectionTool().execute(
        transactions=client.transactions, holdings=client.holdings, metrics=metrics, risk_tolerance=risk_tolerance,
        base_currency="USD", monthly_income=metrics.avg_monthly_income,
    )["anomalies"]


def cp(anomaly):
    return anomaly.evidence["transaction"]["counterparty"]


# --------------------------------------------------------------------------- anomaly rules
PLANTED_C002 = {
    "zscore_outlier": (1, lambda a: cp(a) == "Le Bernardin"),
    "iqr_outlier": (1, lambda a: cp(a) == "Le Bernardin"),
    "large_transaction": (1, lambda a: cp(a) == "Apex Global Holdings Ltd" and a.severity == "critical"),
    "new_counterparty_transfer": (2, lambda a: cp(a) in {"Apex Global Holdings Ltd", "Kestrel Consulting GmbH"}),
    "velocity_burst": (1, lambda a: a.evidence["count"] == 6),
    "unusual_hour": (1, lambda a: cp(a) == "Apex Global Holdings Ltd" and a.evidence["hour"] == 2),
    "duplicate_transaction": (1, lambda a: a.evidence["duplicate"]["counterparty"] == "Shell"
                              and a.evidence["duplicate"]["amount"] == 64.20),
    "cross_border_transfer": (1, lambda a: cp(a) == "Kestrel Consulting GmbH" and a.evidence["foreign_currency"]),
    "spending_trend": (1, lambda a: a.evidence["month"] == "2026-09" and 30 < a.evidence["change_pct"] < 50),
    "concentration": (1, lambda a: a.evidence["symbol"] == "NVDA" and a.evidence["weight_pct"] == 45.0),
    "allocation_mismatch": (1, lambda a: a.evidence["risk_tolerance"] == "conservative"),
    "holding_drawdown": (1, lambda a: a.evidence["symbol"] == "TSLA"),
}


@pytest.fixture(scope="module")
def c002_anomalies():
    return detect("C002_anomalies", "conservative")


@pytest.mark.parametrize("anomaly_type", sorted(PLANTED_C002))
def test_each_rule_finds_its_planted_case(c002_anomalies, anomaly_type):
    expected_count, is_planted = PLANTED_C002[anomaly_type]
    found = [a for a in c002_anomalies if a.type == anomaly_type]
    assert len(found) == expected_count, [a.id for a in found]
    assert all(is_planted(a) for a in found)
    assert all(a.explanation and a.rule_or_method and a.evidence for a in found)


def test_low_cash_buffer_found_on_messy_client():
    found = [a for a in detect("C003_messy", "unknown") if a.type == "low_cash_buffer"]
    assert len(found) == 1 and found[0].evidence["months"] < 1 and found[0].severity == "high"


def test_high_risk_country_transfer():
    t = Transaction(id="t1", timestamp=datetime(2026, 9, 1, 12), amount=5000, direction="debit", type="transfer",
                    counterparty="Unknown Trading Co", currency="USD", country="KP")
    found = detect_cross_border_transfers(DetectionInput([t], [], Metrics(currency="USD"), "moderate", "USD", 9000),
                                          AnomalyThresholds())
    assert len(found) == 1 and found[0].severity == "critical" and found[0].evidence["high_risk_country"]


def test_rules_do_not_fire_on_clean_client():
    assert detect("C001_balanced", "moderate") == []


def test_diversified_funds_are_not_concentration():
    holdings = [Holding(symbol="VOO", asset_class="equity", diversified=True, market_value=900),
                Holding(symbol="BND", asset_class="bond", market_value=100)]
    metrics = Metrics(currency="USD", total_portfolio_value=1000)
    assert detect_concentration(DetectionInput([], holdings, metrics, "moderate", "USD", None), AnomalyThresholds()) == []


def test_a_broken_detector_does_not_hide_other_findings():
    def boom(d, th):
        raise RuntimeError("bad rule")

    holdings = [Holding(symbol="XYZ", asset_class="equity", market_value=900), Holding(symbol="C", asset_class="cash", market_value=100)]
    metrics = Metrics(currency="USD", total_portfolio_value=1000)
    out = AnomalyDetectionTool(detectors=(boom, detect_concentration)).execute(
        transactions=[], holdings=holdings, metrics=metrics, risk_tolerance="moderate", base_currency="USD")
    assert [a.type for a in out["anomalies"]] == ["concentration"]
    assert "boom: RuntimeError: bad rule" in out["detector_errors"][0]


# --------------------------------------------------------------------------- registry
class FlakyTool(Tool):
    name = "flaky"
    description = "fails `failures` times, then succeeds"

    def __init__(self, failures, exc=TransientToolError):
        self.failures, self.exc, self.calls = failures, exc, 0

    def execute(self, **kwargs):
        self.calls += 1
        if self.calls <= self.failures:
            raise self.exc(f"failure {self.calls}")
        return "ok"


def make_registry(**kwargs):
    return ToolRegistry(base_delay_s=0, sleep=lambda s: None, **kwargs)


def test_registry_retries_transient_errors_then_succeeds():
    registry, tool = make_registry(), FlakyTool(failures=2)
    registry.register(tool)
    result = registry.call("flaky")
    assert result.ok and result.data == "ok" and result.attempts == 3 and tool.calls == 3


def test_registry_returns_failure_instead_of_raising_when_retries_run_out():
    registry = make_registry()
    registry.register(FlakyTool(failures=10))
    result = registry.call("flaky")
    assert not result.ok and result.attempts == 3 and result.error_type == "transient"


def test_permanent_errors_are_not_retried():
    registry, tool = make_registry(), FlakyTool(failures=10, exc=ToolError)
    registry.register(tool)
    result = registry.call("flaky")
    assert not result.ok and result.attempts == 1 and tool.calls == 1 and result.error_type == "tool_error"


def test_circuit_breaker_skips_tool_after_n_failed_calls():
    registry, tool = make_registry(breaker_threshold=2), FlakyTool(failures=100)
    registry.register(tool)
    first, second, third = registry.call("flaky"), registry.call("flaky"), registry.call("flaky")
    assert not first.ok and not second.ok
    assert third.error_type == "circuit_open" and third.attempts == 0
    assert tool.calls == 6  # 2 calls x 3 attempts; the third call never reached the tool


def test_success_resets_the_circuit_breaker():
    registry, tool = make_registry(breaker_threshold=2), FlakyTool(failures=3)
    registry.register(tool)
    assert not registry.call("flaky").ok  # 3 failed attempts -> 1 failed call
    assert registry.call("flaky").ok  # succeeds -> counter reset
    assert registry.call("flaky").ok


def test_registry_enforces_timeouts():
    class Slow(Tool):
        name, description, timeout_s = "slow", "sleeps", 0.05

        def execute(self):
            time.sleep(0.3)

    registry = make_registry()
    registry.register(Slow())
    result = registry.call("slow")
    assert not result.ok and result.error_type == "timeout" and result.attempts == 3


def test_unexpected_tool_bug_is_contained():
    class Buggy(Tool):
        name, description = "buggy", "divides by zero"

        def execute(self):
            return 1 / 0

    registry = make_registry()
    registry.register(Buggy())
    result = registry.call("buggy")
    assert not result.ok and result.error_type == "unexpected" and "ZeroDivisionError" in result.error


def test_unknown_tool_and_duplicate_registration():
    registry = make_registry()
    assert registry.call("nope").error_type == "unknown_tool"
    registry.register(FlakyTool(0))
    with pytest.raises(ValueError):
        registry.register(FlakyTool(0))


# --------------------------------------------------------------------------- data tools
def test_client_data_tool_errors(tmp_path):
    (tmp_path / "BAD.json").write_text("{not json", encoding="utf-8")
    tool = ClientDataTool(tmp_path)
    with pytest.raises(NotFoundError):
        tool.execute(client_id="C999")
    with pytest.raises(ToolError, match="not valid JSON"):
        tool.execute(client_id="BAD")
    with pytest.raises(ToolError, match="invalid client id"):
        tool.execute(client_id="../secrets")


def test_crm_tool_missing_record_and_outage():
    registry = make_registry()
    registry.register(CRMTool(MockCRMClient(DATA_DIR / "crm" / "crm_records.json", simulate_missing=True)))
    assert registry.call("crm", client_id="C001").error_type == "not_found"

    registry = make_registry()
    registry.register(CRMTool(MockCRMClient(DATA_DIR / "crm" / "crm_records.json", failure_rate=1.0)))
    result = registry.call("crm", client_id="C001")
    assert result.error_type == "transient" and result.attempts == 3

    registry = make_registry()
    registry.register(CRMTool(MockCRMClient(DATA_DIR / "crm" / "crm_records.json")))
    profile = registry.call("crm", client_id="C002").data
    assert profile.risk_tolerance == "conservative" and profile.source == "crm"


# --------------------------------------------------------------------------- LLM
FACTS = {
    "client": {"name": "Test Client", "risk_tolerance": "moderate", "goals": [], "investment_horizon_years": 10},
    "currency": "USD",
    "risk_score": 42,
    "risk_score_scale": 100,
    "confidence_pct": 90,
    "key_metrics": {"portfolio_value": 250000.0},
    "anomaly_counts": {"active": 1, "high_or_critical": 1, "suppressed_by_advisor": 0},
    "anomalies": [{"id": "concentration:NVDA", "severity": "high", "status": "new",
                   "explanation": "NVDA is 45.0% of the portfolio."}],
    "changes_since_last_review": ["First review on record for this client."],
    "recommendations": [{"id": "R1", "priority": "high", "action": "Reduce NVDA from 45.0% to below 40%.",
                         "rationale": "Concentration risk."}],
}


class StubProvider(LLMProvider):
    name = "stub"

    def __init__(self, response=None, exc=None):
        self.response, self.exc = response, exc

    def generate(self, facts):
        if self.exc:
            raise self.exc
        return self.response


def good_response(summary="Test Client has a risk score of 42 with one high anomaly: NVDA is 45% of the portfolio."):
    return json.dumps({"summary": summary, "recommendations": [
        {"id": "R1", "action": "Trim NVDA from 45.0% to below 40% of the portfolio.", "rationale": "Single-stock risk."}]})


def test_llm_tool_uses_valid_provider_output():
    out = LLMTool(primary=StubProvider(good_response())).execute(facts=FACTS)
    assert out["provider"] == "stub" and out["fallback_reason"] is None
    assert out["narrative"].recommendations[0].action.startswith("Trim NVDA")


@pytest.mark.parametrize("provider, reason", [
    (None, "GROQ_API_KEY"),
    (StubProvider(exc=TransientToolError("HTTP 503")), "HTTP 503"),
    (StubProvider("this is not json"), "ValidationError"),
    (StubProvider(json.dumps({"summary": "A long enough summary text here.", "recommendations": []})), "ids"),
    (StubProvider(good_response("Risk score 42, but the portfolio will grow 87% next year, trust me.")), "not in the facts"),
])
def test_llm_tool_falls_back_to_rule_based(provider, reason):
    out = LLMTool(primary=provider).execute(facts=FACTS)
    assert out["provider"] == "rule_based"
    assert reason in out["fallback_reason"]
    assert "risk score of 42/100" in out["narrative"].summary
    assert out["narrative"].recommendations[0].id == "R1"


def test_grounding_check_allows_known_and_small_numbers():
    assert ungrounded_numbers("Score 42 of 100, NVDA at 45%, review in 6 months", FACTS) == []
    assert ungrounded_numbers("Expect 87% growth", FACTS) == [87.0]


def test_groq_provider_maps_http_errors_without_network(monkeypatch):
    class FakeResponse:
        status_code, ok, text = 503, False, "unavailable"

    monkeypatch.setattr("wealth_advisor.tools.llm.requests.post", lambda *a, **k: FakeResponse())
    with pytest.raises(TransientToolError):
        GroqProvider("key", "model").generate(FACTS)
    out = LLMTool(primary=GroqProvider("key", "model")).execute(facts=FACTS)
    assert out["provider"] == "rule_based" and "HTTP 503" in out["fallback_reason"]
